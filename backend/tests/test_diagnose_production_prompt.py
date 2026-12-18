"""Offline diagnostics only: synthetic policy text, immutable output and SQLite RO."""

from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from cryptography.fernet import Fernet
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

from app.agent import evidence_pipeline, legacy_prompts_v220
from app.main import create_app
from app.models import (
    AgentConfiguration, Analysis, EvidenceDisplayJob, ProductionPromotion, PromptPolicyState,
    PromptPolicyVersion, TestRun as NamedRun, VLLMProfile,
)
from app.services import prompt_snapshots
from app.services.candidate_configurations import configuration_digest
from app.services.crypto import CryptoService
from app.services.evidence_display_jobs_v4 import capture_display_profile, editor_metadata
from app.services.evidence_editor import capture_editor_profile
from app.services.prompt_policies import content_hash
from app.services.prompt_snapshots import PromptSnapshotError
from test_service_api_keys import login


SPEC = importlib.util.spec_from_file_location("diagnose_production_prompt",
    Path(__file__).resolve().parents[1] / "scripts" / "diagnose_production_prompt.py")
diagnostic = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(diagnostic)
PRIVATE = "SYNTHETIC_PRIVATE_TEXT_MUST_NOT_APPEAR"


@pytest.fixture
def state(monkeypatch):
    crypto = CryptoService(Fernet.generate_key().decode(), "synthetic-diagnostic-key")
    policy = SimpleNamespace(id="00000000-0000-4000-8000-000000000001", version_number=1,
        policy_ciphertext=crypto.encrypt_text(PRIVATE), content_hash=content_hash(PRIVATE))
    prompt = prompt_snapshots._build_snapshot(policy, crypto, rules=legacy_prompts_v220)
    document = {"prompt": prompt.metadata(), "evidence_pipeline": prompt.evidence_pipeline}
    approval = SimpleNamespace(kind="baseline", snapshot_json=document,
        configuration_hash=configuration_digest(document), source_test_run_id=None)
    active = SimpleNamespace(active_version_id=policy.id)
    run = SimpleNamespace(prompt_policy_version_id=prompt.policy_version_id,
        prompt_version=prompt.prompt_version, prompt_snapshot_ciphertext=crypto.encrypt_text(prompt.model_dump_json()))
    value = SimpleNamespace(crypto=crypto, policy=policy, approval=approval, active=active, run=run)

    class Database:
        def get(self, model, identifier):
            if model is PromptPolicyState:
                return value.active
            if model is PromptPolicyVersion:
                return value.policy if identifier == policy.id else None
            raise AssertionError("unexpected diagnostic read")

        def scalar(self, statement):
            return value.run

    value.db = Database()
    monkeypatch.setattr(prompt_snapshots, "approved_production_record", lambda _db: value.approval)
    return value


def output(state):
    result = diagnostic.diagnose(state.db, state.crypto)
    encoded = json.dumps(result)
    assert PRIVATE not in encoded
    assert state.policy.id not in encoded
    assert state.policy.policy_ciphertext not in encoded
    return result


def rehash(state):
    state.approval.configuration_hash = configuration_digest(state.approval.snapshot_json)


def test_valid_baseline_uses_existing_archived_prompt_and_checksums(state):
    assert output(state) == {"diagnostic_version": 3, "status": "ok",
        "codes": ["production_prompt_ok"], "rules_version": "waf-system-v2.20"}


def test_display_only_release_keeps_exact_approved_manifest_and_instructions(state):
    from app.agent import legacy_prompts_v247
    from app.services.pipeline_artifacts import pipeline_artifact_scope

    prompt = prompt_snapshots._build_snapshot(state.policy, state.crypto, rules=legacy_prompts_v247)
    # Exact file and manifest identities of the deployed KST-only release.
    saved = deepcopy(prompt.evidence_pipeline)
    saved["files"]["../services/signature_explanations.py"] = (
        "0bfb7e5999f623821b6abf76a4e2e5dbaf69387e3893ab437616715aac5dda9e")
    saved["sha256"] = "f681b71711463ae607bd18967e164eb39b482bcb738426a86d1d164cb248eb36"
    state.approval.snapshot_json = {"prompt": prompt.metadata(), "evidence_pipeline": saved}
    rehash(state)
    assert output(state)["codes"] == ["production_prompt_ok"]
    with pipeline_artifact_scope():
        approved = prompt_snapshots.approved_production_prompt(state.db, state.crypto)
        assert approved.evidence_pipeline == saved
        assert approved.primary_instructions == prompt.primary_instructions
        saved["files"]["input_builder_v245.py"] = "a" * 64
        identity = {k: v for k, v in saved.items() if k != "sha256"}
        saved["sha256"] = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        rehash(state)
        with pytest.raises(PromptSnapshotError):
            prompt_snapshots.approved_production_prompt(state.db, state.crypto)
    assert "implementation_manifest_mismatch" in output(state)["codes"]


def test_no_approval_does_not_create_a_policy_or_baseline(state):
    state.approval = None
    assert output(state)["codes"] == ["production_approval_missing"]


def test_record_digest_and_unknown_archive_have_distinct_diagnostics(state):
    state.approval.configuration_hash = "0" * 64
    assert "production_record_digest_mismatch" in output(state)["codes"]
    state.approval.snapshot_json["prompt"]["fixed_rules_version"] = PRIVATE
    rehash(state)
    result = output(state)
    assert "archived_rules_unavailable" in result["codes"]
    assert "rules_version" not in result


@pytest.mark.parametrize("change,code", [
    ("missing_state", "active_policy_state_missing"),
    ("missing_version", "active_policy_version_missing"),
    ("different_policy", "active_policy_mismatch"),
    ("ciphertext", "active_policy_decryption_failed"),
    ("digest", "active_policy_digest_mismatch"),
])
def test_active_policy_failures_are_specific_and_do_not_echo_values(state, change, code):
    if change == "missing_state":
        state.active = None
    elif change == "missing_version":
        state.active.active_version_id = "not-an-existing-policy"
    elif change == "different_policy":
        state.approval.snapshot_json["prompt"]["policy_version_id"] = "other-policy"
        rehash(state)
    elif change == "ciphertext":
        state.policy.policy_ciphertext = PRIVATE
    else:
        state.policy.content_hash = "0" * 64
    assert code in output(state)["codes"]


@pytest.mark.parametrize("change,code", [
    ("missing", "source_test_run_missing"),
    ("decrypt", "source_prompt_decryption_failed"),
    ("row_binding", "stored_prompt_metadata_mismatch"),
    ("saved_metadata", "stored_prompt_metadata_mismatch"),
])
def test_promotion_checks_source_test_snapshot_without_reconstructing_it(state, change, code):
    state.approval.kind = "promotion"
    if change == "missing":
        state.run = None
    elif change == "decrypt":
        state.run.prompt_snapshot_ciphertext = PRIVATE
    elif change == "row_binding":
        state.run.prompt_version = PRIVATE
    else:
        state.approval.snapshot_json["prompt"]["reserved_tokens"] += 1
        rehash(state)
    assert code in output(state)["codes"]


def test_successful_promotion_uses_the_stored_source_instructions(state):
    state.approval.kind = "promotion"
    assert output(state)["codes"] == ["production_prompt_ok"]


def test_promotion_does_not_require_baseline_archive_lookup(state, monkeypatch):
    state.approval.kind = "promotion"

    def unavailable(_expected):
        raise ValueError("synthetic archive unavailable")

    monkeypatch.setattr(prompt_snapshots, "_baseline_rules", unavailable)
    assert output(state)["codes"] == ["production_prompt_ok"]


def test_manifest_mismatch_counts_all_names_but_only_prints_trusted_artifact_names(state):
    saved = deepcopy(state.approval.snapshot_json)
    saved["evidence_pipeline"]["files"]["source_blocks.py"] = "0" * 64
    saved["evidence_pipeline"]["files"]["/private/" + PRIVATE] = "0" * 64
    state.approval.snapshot_json = saved
    rehash(state)
    result = output(state)
    assert "implementation_manifest_mismatch" in result["codes"]
    assert result["artifact_mismatch_count"] == 2
    assert result["artifact_files"] == ["source_blocks.py"]


def test_missing_source_artifact_reports_only_a_trusted_relative_name(state, monkeypatch):
    target = (Path(evidence_pipeline.__file__).parent / "source_blocks.py").resolve()
    original = Path.is_file
    monkeypatch.setattr(Path, "is_file", lambda path: False if path.resolve() == target else original(path))
    result = output(state)
    assert "implementation_artifact_missing" in result["codes"]
    assert result["artifact_missing_count"] == 1
    assert result["artifact_files"] == ["source_blocks.py"]


def test_sqlite_connection_is_uri_read_only_and_query_only_even_if_disabled(tmp_path):
    path = tmp_path / "synthetic % ? database.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE unchanged (value TEXT)")
        db.execute("INSERT INTO unchanged VALUES ('synthetic')")
    before = path.read_bytes()
    engine = diagnostic.readonly_engine(URL.create("sqlite+pysqlite", database=str(path)))
    try:
        with engine.connect() as connection:
            assert connection.scalar(text("PRAGMA query_only")) == 1
            assert connection.scalar(text("SELECT value FROM unchanged")) == "synthetic"
            connection.exec_driver_sql("PRAGMA query_only=OFF")
            with pytest.raises(OperationalError):
                connection.exec_driver_sql("INSERT INTO unchanged VALUES ('not-allowed')")
    finally:
        engine.dispose()
    assert path.read_bytes() == before


def test_read_only_open_does_not_create_a_missing_database(tmp_path):
    path = tmp_path / "not-created.sqlite"
    engine = diagnostic.readonly_engine("sqlite+pysqlite:///" + str(path))
    try:
        with pytest.raises(OperationalError):
            engine.connect()
    finally:
        engine.dispose()
    assert not path.exists()


@pytest.mark.parametrize("url", ["sqlite://", "sqlite:///:memory:",
    "sqlite:///file:synthetic?mode=rw&uri=true", "sqlite:///synthetic?mode=rw", "postgresql://private"])
def test_unsupported_or_ambiguous_database_urls_are_rejected_without_connecting(url):
    with pytest.raises(ValueError):
        diagnostic.readonly_engine(url)


def test_main_never_prints_exception_config_or_database_paths(tmp_path, monkeypatch, capsys):
    path = tmp_path / (PRIVATE + ".sqlite")
    sqlite3.connect(path).close()
    settings = SimpleNamespace(database_url="sqlite:///" + str(path),
        data_encryption_key=Fernet.generate_key().decode(), encryption_key_version=PRIVATE)

    def fail(*_args):
        raise RuntimeError(PRIVATE + " " + str(path))

    monkeypatch.setattr(diagnostic, "diagnose", fail)
    assert diagnostic.main(settings) == 1
    captured = capsys.readouterr()
    assert json.loads(captured.out)["codes"] == ["diagnostic_unavailable"]
    assert PRIVATE not in captured.out + captured.err
    assert str(path) not in captured.out + captured.err


@pytest.fixture
def file_client(settings, tmp_path):
    settings = settings.model_copy(update={"database_url": f"sqlite+pysqlite:///{tmp_path / 'production.sqlite'}"})
    with TestClient(create_app(settings, create_schema=True), headers={"Origin": "http://testserver"}) as client:
        login(client)
        assert client.get("/api/v1/admin/production-configurations").status_code == 200
        yield client


def test_main_reads_an_app_created_production_baseline(file_client, capsys):
    assert diagnostic.main(file_client.app.state.settings) == 0
    result = json.loads(capsys.readouterr().out)
    assert result["codes"] == ["production_prompt_ok", "production_configuration_ok", "production_overview_ok"]


def test_valid_prompt_and_mismatched_editor_reproduce_the_overview_503(file_client, capsys):
    sessions = file_client.app.state.session_factory
    with sessions() as db:
        profile = VLLMProfile(name=PRIVATE, model_name="synthetic", base_url="http://192.0.2.1:8000/v1")
        db.add(profile)
        db.flush()
        approval = db.scalar(select(ProductionPromotion))
        approval.snapshot_json = {**approval.snapshot_json,
                                  "evidence_editor": editor_metadata(capture_display_profile(profile))}
        approval.configuration_hash = configuration_digest(approval.snapshot_json)
        db.add(AgentConfiguration(id=1, production_evidence_editor_enabled=True,
                                  production_evidence_editor_profile_id=profile.id))
        profile_id = profile.id
        db.commit()

    assert file_client.get("/api/v1/admin/production-configurations/overview").status_code == 200
    with sessions() as db:
        db.get(VLLMProfile, profile_id).timeout_seconds += 1
        db.commit()

    response = file_client.get("/api/v1/admin/production-configurations/overview")
    assert response.status_code == 503
    assert response.json() == {"detail": "prompt_snapshot_invalid"}
    assert file_client.get("/api/v1/admin/production-configurations").status_code == 503
    runtime = file_client.get("/api/v1/admin/runtime/status")
    assert runtime.status_code == 200, runtime.text
    assert runtime.json()["production_configuration"] is None
    assert runtime.json()["production_configuration_error"] == "prompt_snapshot_invalid"
    assert "latency_summary" in runtime.json()
    assert diagnostic.main(file_client.app.state.settings) == 1
    stdout = capsys.readouterr().out
    assert PRIVATE not in stdout and profile_id not in stdout
    result = json.loads(stdout)
    assert result["codes"] == ["production_prompt_ok", "production_evidence_editor_invalid"]
    assert result["evidence_editor_checks"] == {
        "approved_enabled": True, "profile_matches": True, "profile_settings_match": False,
        "version": "evidence-display-editor-v4", "implementation_matches": True, "instructions_match": True,
    }


@pytest.mark.parametrize("source", ["approved_test", "production_history", None])
def test_editor_only_artifact_drift_identifies_files_from_authenticated_history(file_client, monkeypatch, capsys, source):
    sessions = file_client.app.state.session_factory
    crypto = file_client.app.state.crypto
    with sessions() as db:
        profile = VLLMProfile(name=PRIVATE, model_name="synthetic", base_url="http://192.0.2.1:8000/v1")
        db.add(profile)
        db.flush()
        approval = db.scalar(select(ProductionPromotion))
        original = capture_display_profile(profile)
        editor_ciphertext = crypto.encrypt_text(original.model_dump_json())
        if source == "approved_test":
            prompt = prompt_snapshots.approved_production_prompt(db, crypto)
            run = NamedRun(name=PRIVATE, kind="dataset", source_system="synthetic-editor-drift",
                           idempotency_key="synthetic-editor-drift", request_hash="0" * 64, execution_mode="moduagent",
                           prompt_snapshot_ciphertext=crypto.encrypt_text(prompt.model_dump_json()),
                           prompt_policy_version_id=prompt.policy_version_id, prompt_version=prompt.prompt_version,
                           display_editor_snapshot_ciphertext=editor_ciphertext,
                           encryption_key_version=crypto.key_version, created_by="synthetic")
            db.add(run)
            db.flush()
            approval.kind = "promotion"
            approval.source_test_run_id = run.id
        elif source == "production_history":
            analysis = Analysis(source_system="synthetic-editor-drift", event_id="synthetic-editor-drift",
                company_name=PRIVATE, src_ip="192.0.2.2", dest_ip="192.0.2.3", waf_vendor="generic", waf_action="D",
                analysis_purpose="production", payload_ciphertext=crypto.encrypt_text(PRIVATE),
                production_configuration_id=approval.id, encryption_key_version=crypto.key_version)
            db.add(analysis)
            db.flush()
            db.add(EvidenceDisplayJob(analysis_id=analysis.id, snapshot_ciphertext=editor_ciphertext,
                                      encryption_key_version=crypto.key_version))
        approval.snapshot_json = {**approval.snapshot_json, "evidence_editor": editor_metadata(original)}
        approval.configuration_hash = configuration_digest(approval.snapshot_json)
        db.add(AgentConfiguration(id=1, production_evidence_editor_enabled=True,
                                  production_evidence_editor_profile_id=profile.id))
        profile_id = profile.id
        db.commit()

    before_response = file_client.get("/api/v1/admin/production-configurations")
    assert before_response.status_code == 200, before_response.text
    before = before_response.json()
    original_read = Path.read_bytes
    def changed_source(path):
        data = original_read(path)
        return data + b"\n# synthetic drift\n" if path.name == "evidence_display_jobs.py" else data
    monkeypatch.setattr(Path, "read_bytes", changed_source)

    response = file_client.get("/api/v1/admin/production-configurations/overview")
    assert response.status_code == 200, response.text
    overview = response.json()
    production = overview["production"]
    assert production["configuration_warning"] == "production_evidence_editor_implementation_mismatch"
    assert production["drifted"] is True
    assert production["snapshot"] == before["snapshot"]
    assert production["profile_names"] == before["profile_names"]
    assert production["version_names"] == before["version_names"]
    assert overview["evaluation"] is None
    assert overview["setup"]["production_state"] == "blocked"

    current = file_client.get("/api/v1/admin/production-configurations")
    assert current.status_code == 200, current.text
    assert current.json()["configuration_warning"] == production["configuration_warning"]
    assert current.json()["evaluation"] is None
    runtime = file_client.get("/api/v1/admin/runtime/status")
    assert runtime.status_code == 200, runtime.text
    runtime_document = runtime.json()
    assert runtime_document["production_configuration"]["configuration_warning"] == production["configuration_warning"]
    assert "production_configuration_error" not in runtime_document
    assert set(runtime_document["queue"]) == {"pending", "processing"}
    assert "sample_count" in runtime_document["latency_summary"]
    assert "completion_throughput" in runtime_document
    # Read-only status recovery never authorizes a changed editor at admission.
    with sessions() as db:
        with pytest.raises(PromptSnapshotError):
            capture_editor_profile(db.get(VLLMProfile, profile_id), db=db)
    assert diagnostic.main(file_client.app.state.settings) == 1
    stdout = capsys.readouterr().out
    assert PRIVATE not in stdout and editor_ciphertext not in stdout
    result = json.loads(stdout)
    assert result["codes"] == ["production_prompt_ok", "production_evidence_editor_invalid"]
    checks = result["evidence_editor_checks"]
    assert checks["profile_settings_match"] and checks["instructions_match"]
    assert checks["implementation_matches"] is False
    assert checks["approved_implementation_hash"] == original.implementation_hash
    assert checks["artifact_manifest_source"] == source
    if source is None:
        assert "artifact_files" not in checks and "artifact_mismatch_count" not in checks
    else:
        assert checks["artifact_files"] == ["evidence_display_jobs.py"]
        assert checks["artifact_mismatch_count"] == 1


def test_metadata_with_an_unknown_null_field_fails_the_running_prompt_check(file_client, capsys):
    with file_client.app.state.session_factory() as db:
        approval = db.scalar(select(ProductionPromotion))
        approval.snapshot_json = {**approval.snapshot_json, "prompt": {**approval.snapshot_json["prompt"], PRIVATE: None}}
        approval.configuration_hash = configuration_digest(approval.snapshot_json)
        db.commit()

    for path in ("/api/v1/admin/production-configurations", "/api/v1/admin/production-configurations/overview"):
        response = file_client.get(path)
        assert response.status_code == 503, response.text
        assert response.json() == {"detail": "prompt_snapshot_invalid"}
    runtime = file_client.get("/api/v1/admin/runtime/status")
    assert runtime.status_code == 200, runtime.text
    assert runtime.json()["production_configuration"] is None
    assert runtime.json()["production_configuration_error"] == "prompt_snapshot_invalid"
    assert diagnostic.main(file_client.app.state.settings) == 1
    stdout = capsys.readouterr().out
    assert PRIVATE not in stdout
    assert json.loads(stdout)["codes"] == ["approved_prompt_runtime_check_failed"]
