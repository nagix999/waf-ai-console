import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app


@pytest.fixture(autouse=True)
def legacy_evidence_editor_admissions(monkeypatch, request):
    """Opt-in replay of archived Editor/qualification contracts only.

    New display-job tests deliberately omit this marker and exercise the real
    asynchronous qualification gate. Old worker fixtures must keep their old
    ID-only, same-source editor instead of silently adopting a new contract.
    """
    historical = {"legacy_v220_admissions", "legacy_v221_admissions", "legacy_evidence_editor_admissions"}
    if not any(historical.intersection(marker.args) for marker in request.node.iter_markers("usefixtures")):
        return
    from app.services import evidence_display_jobs, evidence_display_jobs_v2, evidence_display_jobs_v3, evidence_display_jobs_v4
    from app.services.evidence_editor import capture_editor_profile
    monkeypatch.setattr(evidence_display_jobs, "capture_display_profile", capture_editor_profile)
    monkeypatch.setattr(evidence_display_jobs_v2, "capture_display_profile", capture_editor_profile)
    monkeypatch.setattr(evidence_display_jobs_v3, "capture_display_profile", capture_editor_profile)
    monkeypatch.setattr(evidence_display_jobs_v4, "capture_display_profile", capture_editor_profile)


@pytest.fixture(autouse=True)
def legacy_v220_admissions(monkeypatch, request):
    """Replay archived worker contracts without replacing their runtime code.

    v2.21 has its own execution, policy, recovery and mixed-runtime suites.
    Tests that call the frozen worker directly must admit its frozen rules,
    rather than asking an archived engine to execute the latest candidate.
    """
    # Autouse ordering makes the opt-in take effect before a client captures
    # the initial Production baseline. Unmarked current-version suites stay on
    # the actual latest candidate.
    if not any("legacy_v220_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v220
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v220)


@pytest.fixture(autouse=True)
def legacy_v221_admissions(monkeypatch, request):
    """Replay archived v2.21 admissions without changing its frozen engine.

    Only explicitly marked historical suites bind the final saved v2.21
    reasoning revision. Unmarked suites keep the real current candidate, and
    local monkeypatch contexts may still exercise older v2.21 text revisions.
    """
    if not any("legacy_v221_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v221_reasoning
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v221_reasoning)


@pytest.fixture(autouse=True)
def legacy_v222_admissions(monkeypatch, request):
    """Replay pre-semantics v2.22 text with the unchanged v2.22 execution.

    This opt-in only pins the saved instructions; current unmarked tests and
    the independent display-job qualification gate are not replaced.
    """
    if not any("legacy_v222_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v222
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v222)


@pytest.fixture(autouse=True)
def legacy_v222_capture_admissions(monkeypatch, request):
    """Replay the final v2.22 text, never the v2.23 reference-input engine.

    Historical suites opt in explicitly. Current unmarked cases still exercise
    the new candidate and its separate signature-description provenance.
    """
    if not any("legacy_v222_capture_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v222_capture
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v222_capture)


@pytest.fixture(autouse=True)
def legacy_v223_admissions(monkeypatch, request):
    """Explicitly replay v2.23 inputs without upgrading its frozen worker."""
    if not any("legacy_v223_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v223
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v223)


@pytest.fixture(autouse=True)
def legacy_v224_admissions(monkeypatch, request):
    """Replay the final saved v2.24 instructions with its frozen runtime."""
    if not any("legacy_v224_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v224_semantics
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v224_semantics)


@pytest.fixture(autouse=True)
def legacy_v226_admissions(monkeypatch, request):
    """Replay archived v2.26 schemas without rewriting pinned execution files."""
    if not any("legacy_v226_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v226
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v226)


@pytest.fixture(autouse=True)
def legacy_v227_admissions(monkeypatch, request):
    """Replay archived v2.27 admissions with its unchanged nested contract."""
    if not any("legacy_v227_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v227
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v227)


@pytest.fixture(autouse=True)
def legacy_v228_admissions(monkeypatch, request):
    """Replay archived v2.28 admissions without weakening its strict graph."""
    if not any("legacy_v228_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v228
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v228)


@pytest.fixture(autouse=True)
def legacy_v229_admissions(monkeypatch, request):
    """Replay archived v2.29 admissions and its original source checks."""
    if not any("legacy_v229_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v229
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v229)


@pytest.fixture(autouse=True)
def legacy_v230_admissions(monkeypatch, request):
    """Replay archived v2.30 admissions without later decision reconsideration."""
    if not any("legacy_v230_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v230
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v230)


@pytest.fixture(autouse=True)
def legacy_v231_admissions(monkeypatch, request):
    """Replay archived v2.31 admissions with the exact historical contract."""
    if not any("legacy_v231_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v231
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v231)


@pytest.fixture(autouse=True)
def legacy_v235_admissions(monkeypatch, request):
    """Replay rejected-output observation without adopting newer repair rules."""
    if not any("legacy_v235_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v235
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v235)


@pytest.fixture(autouse=True)
def legacy_v236_admissions(monkeypatch, request):
    """Replay flat interpretation semantics under its original frozen input."""
    if not any("legacy_v236_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v236
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v236)


@pytest.fixture(autouse=True)
def legacy_v237_admissions(monkeypatch, request):
    """Replay explicitly pinned contribution semantics, not the live default."""
    if not any("legacy_v237_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v237
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v237)


@pytest.fixture(autouse=True)
def legacy_v238_admissions(monkeypatch, request):
    """Replay source-checked mixed dependencies without adopting new recovery."""
    if not any("legacy_v238_admissions" in marker.args
               for marker in request.node.iter_markers("usefixtures")):
        return
    import app.agent
    from app.agent import legacy_prompts_v238
    monkeypatch.setattr(app.agent, "prompts", legacy_prompts_v238)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        database_url="sqlite+pysqlite:///:memory:",
        admin_username="admin",
        admin_password="test-password",
        session_secret="test-session-secret-that-is-long-enough",
        data_encryption_key="AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
    )


@pytest.fixture
def client(settings: Settings):
    app = create_app(settings, create_schema=True)
    # Simulate the same-origin header browsers send on state-changing requests.
    # Security regressions use separate raw clients to exercise missing headers.
    with TestClient(app, headers={"Origin": "http://testserver"}) as test_client:
        yield test_client


@pytest.fixture
def registered_vllm_target(client):
    """Explicit synthetic authorization; the default client remains fail-closed."""
    from app.models import InternalEgressTarget

    with client.app.state.session_factory() as db:
        target = InternalEgressTarget(ip_address="10.0.0.10", port=8000, description="Synthetic offline fixture")
        db.add(target)
        db.commit()
        return target.id


@pytest.fixture
def legacy_parser_authoring_contracts(monkeypatch):
    """Exercise historical model-only jobs after the default admission advances.

    This fixture is explicitly selected by versioned regression modules, never
    by new code-first tests. Admission/authentication still use the real API;
    the encrypted job is then frozen as an older queued contract before work.
    """
    from app.services import parser_workbench as common
    from app.services import parser_workbench_jobs_v2 as jobs

    monkeypatch.setattr(jobs, "DISCOVERY_CONTRACT", 5)
    enqueue = jobs.enqueue_job

    def historical(db, crypto, identifier, payload, actor, kind):
        row = enqueue(db, crypto, identifier, payload, actor, kind)
        document = common._decrypt(crypto, row.request_ciphertext)
        if kind != "rule_generation" or document.get("rule_contract_version") not in (7, 8, 9, 10, 11, 12):
            return row
        if "samples_source" in document:
            frozen, _ = common.documents(common.get_session(db, identifier), crypto)
            document = jobs.hydrate_request(document, frozen)
            document.pop("samples_source")
        automatic = document.get("auto_regroup_failed") is True
        document["rule_contract_version"] = 6 if automatic else 5
        document.pop("code_first_policy", None)
        document.pop("match_semantics_policy", None)
        document.pop("match_repair_policy", None)
        for key in ("authoring_strategy_policy", "iterative_authoring_policy", "retained_groups", "validation_selected_group_ids", "generation_schema_policy"):
            document.pop(key, None)
        document.pop("http_authoring_quality_policy", None)
        if automatic:
            from app.services.parser_auto_authoring import POLICY
            document["automatic_regroup_policy"] = dict(POLICY)
        document.pop("auto_regroup_failed", None)
        if not automatic:
            for key in ("automatic_regroup_policy", "workbench_id", "state_group_count"):
                document.pop(key, None)
        row.request_ciphertext = crypto.encrypt_text(common.canonical(document))
        metadata = dict(row.metadata_json)
        metadata["call_limit"] = len(document["groups"]) + 2 + (8 if automatic else 0)
        if not automatic:
            metadata.pop("progress_schema_version", None)
        row.metadata_json = metadata
        return row

    monkeypatch.setattr(jobs, "enqueue_job", historical)


@pytest.fixture
def legacy_parser_code_first_contract(monkeypatch):
    """Keep contract 7/8/9 regression modules explicit after admission moves on."""
    from app.services import parser_workbench as common, parser_workbench_jobs_v2 as jobs
    from app.services.parser_auto_authoring import POLICY
    enqueue = jobs.enqueue_job
    def historical(db, crypto, identifier, payload, actor, kind):
        row = enqueue(db, crypto, identifier, payload, actor, kind)
        document = common._decrypt(crypto, row.request_ciphertext)
        if kind == "rule_generation" and document.get("rule_contract_version") in (10, 11, 12):
            document["rule_contract_version"] = 9
            for key in ("authoring_strategy_policy", "iterative_authoring_policy", "retained_groups", "validation_selected_group_ids", "generation_schema_policy"):
                document.pop(key, None)
            document.pop("http_authoring_quality_policy", None)
            automatic = document["auto_regroup_failed"]
            document["automatic_regroup_policy"] = dict(POLICY) if automatic else None
            row.request_ciphertext = crypto.encrypt_text(common.canonical(document))
            row.metadata_json = {**row.metadata_json, "call_limit": len(document["groups"]) + 2 + (8 if automatic else 0)}
        return row
    monkeypatch.setattr(jobs, "enqueue_job", historical)


@pytest.fixture
def legacy_parser_iterative_contract(monkeypatch):
    """Exercise frozen contract 10 after new requests advance."""
    from app.services import parser_workbench as common, parser_workbench_jobs_v2 as jobs
    enqueue = jobs.enqueue_job
    def historical(db, crypto, identifier, payload, actor, kind):
        row = enqueue(db, crypto, identifier, payload, actor, kind)
        document = common._decrypt(crypto, row.request_ciphertext)
        if kind == "rule_generation" and document.get("rule_contract_version") in (11, 12):
            document["rule_contract_version"] = 10
            document.pop("generation_schema_policy", None)
            document.pop("http_authoring_quality_policy", None)
            row.request_ciphertext = crypto.encrypt_text(common.canonical(document))
        return row
    monkeypatch.setattr(jobs, "enqueue_job", historical)


@pytest.fixture
def event_payload() -> dict:
    return {
        "event_id": "evt-001",
        "company_name": "Example Corp",
        "src_ip": "192.0.2.10",
        "dest_ip": "198.51.100.20",
        "src_port": 43122,
        "dest_port": 443,
        "payload": "GET /search?q=test HTTP/1.1\r\nHost: example.internal\r\nCookie: session=fixture\r\n\r\n",
        "signature": "Synthetic Signature",
        "event_name": "fixture-event",
        "waf_vendor": "generic",
        "waf_action": "D",
        "future_vendor_field": "preserved",
    }


@pytest.fixture
def service_headers(client) -> dict[str, str]:
    """Opt-in synthetic DB credential, never an environment authentication path."""
    from app.api_key_schemas import ServiceApiKeyCreate
    from app.services.service_api_keys import issue_key

    with client.app.state.session_factory() as db:
        _key, raw = issue_key(db, ServiceApiKeyCreate(
            name="Synthetic test parser", source_system="test-parser", scopes=["ingest", "review"],
        ), "synthetic-fixture")
        db.commit()
    return {"x-api-key": raw}
