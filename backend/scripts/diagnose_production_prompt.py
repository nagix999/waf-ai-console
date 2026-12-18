"""Read-only Production prompt diagnosis; prints no configuration contents.

Run in the existing API container, without copying or executing app.main:
docker compose -p waf-standalone exec -T api python -B - < backend/scripts/diagnose_production_prompt.py
"""

import hashlib
import hmac
import importlib
import json
from pathlib import Path
import re
from sqlite3 import SQLITE_READONLY

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import URL, make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, load_only


DIAGNOSTIC_VERSION = 3


def readonly_engine(database_url):
    url = make_url(database_url)
    if url.get_backend_name() != "sqlite" or not url.database or url.database == ":memory:":
        raise ValueError("diagnostic_requires_file_sqlite")
    # Do not carry arbitrary URI options or invoke the application's WAL/bootstrap.
    if url.database.startswith("file:") or url.query:
        raise ValueError("diagnostic_requires_plain_sqlite_url")
    uri = Path(url.database).resolve().as_uri()
    engine = create_engine(URL.create("sqlite+pysqlite", database=uri,
        query={"mode": "ro", "uri": "true"}), hide_parameters=True,
        connect_args={"timeout": 5})

    @event.listens_for(engine, "connect")
    def query_only(connection, _record):
        connection.execute("PRAGMA query_only=ON")

    return engine


def _pipeline_module():
    import app.agent

    root = Path(app.agent.__file__).parent
    versions = [int(match[1]) for path in root.glob("evidence_pipeline_v*.py")
                if (match := re.fullmatch(r"evidence_pipeline_v(\d+)\.py", path.name))]
    name = f"evidence_pipeline_v{max(versions)}" if versions else "evidence_pipeline"
    return importlib.import_module(f"app.agent.{name}")


def _known_files(module, rules_version):
    """Only local, trusted manifest definitions may supply paths or filenames."""
    selected = module
    while selected is not None and getattr(selected, "RULES_VERSION", None) != rules_version:
        selected = getattr(selected, "previous", getattr(selected, "legacy", None))
    names = set()
    while selected is not None:
        names.update(getattr(selected, "_FILES", ()))
        selected = getattr(selected, "previous", getattr(selected, "legacy", None))
    return sorted(name for name in names if isinstance(name, str)
                  and re.fullmatch(r"(?:\.\./(?:services/)?)?[A-Za-z0-9_]+\.py", name))


def diagnose(db, crypto):
    from app.models import PromptPolicyState, PromptPolicyVersion, TestRun
    from app.services.candidate_configurations import configuration_digest
    from app.services.prompt_policies import read_policy_text
    from app.services.prompt_snapshots import (
        _baseline_rules, _build_snapshot, approved_production_record,
        load_analysis_prompt,
    )

    result = {"diagnostic_version": DIAGNOSTIC_VERSION, "status": "attention", "codes": []}
    codes = result["codes"]
    record = approved_production_record(db)
    if record is None:
        codes.append("production_approval_missing")
        return result
    document = record.snapshot_json
    try:
        if (not isinstance(record.configuration_hash, str)
                or not hmac.compare_digest(configuration_digest(document), record.configuration_hash)):
            codes.append("production_record_digest_mismatch")
    except (ValueError, TypeError):
        codes.append("production_record_digest_mismatch")
    try:
        expected = document["prompt"]
        if not isinstance(expected, dict):
            raise ValueError()
        rules_version = expected["fixed_rules_version"]
        policy_id = expected["policy_version_id"]
    except (ValueError, TypeError, KeyError, AttributeError):
        codes.append("production_record_metadata_invalid")
        return result
    if isinstance(rules_version, str) and re.fullmatch(r"waf-system-v\d{1,3}\.\d{1,3}", rules_version):
        result["rules_version"] = rules_version

    pipeline = _pipeline_module()
    baseline_options = {}
    missing = [name for name in _known_files(pipeline, rules_version)
               if not (Path(pipeline.__file__).parent / name).is_file()]
    if missing:
        codes.append("implementation_artifact_missing")
        result.update(artifact_missing_count=len(missing), artifact_files=missing)
    else:
        live = saved = None
        try:
            live = pipeline.pipeline_for_rules(rules_version)
            saved = document.get("evidence_pipeline")
            validated = pipeline.validate_pipeline_snapshot(saved, rules_version)
            # Older containers only accept the live manifest. Pass a historical
            # one only when this runtime has authenticated it in full.
            if validated is not None and validated == saved and saved != live:
                baseline_options["approved_pipeline"] = validated
        except (ValueError, TypeError) as exc:
            codes.append("implementation_artifact_unavailable" if str(exc) == "evidence_pipeline_unavailable"
                         else "implementation_manifest_mismatch")
            if isinstance(live, dict) and isinstance(saved, dict):
                current_files, saved_files = live.get("files", {}), saved.get("files", {})
                if isinstance(current_files, dict) and isinstance(saved_files, dict):
                    different = {name for name in set(current_files) | set(saved_files)
                                 if current_files.get(name) != saved_files.get(name)}
                    result["artifact_mismatch_count"] = len(different)
                    # Never echo extra keys or paths supplied by stored JSON.
                    result["artifact_files"] = sorted(different & set(_known_files(pipeline, rules_version)))

    state = db.get(PromptPolicyState, 1)
    active = db.get(PromptPolicyVersion, state.active_version_id) if state is not None else None
    if state is None:
        codes.append("active_policy_state_missing")
    elif active is None:
        codes.append("active_policy_version_missing")
    else:
        if state.active_version_id != policy_id:
            codes.append("active_policy_mismatch")
        try:
            read_policy_text(active, crypto)
        except ValueError as exc:
            codes.append("active_policy_digest_mismatch" if getattr(exc, "code", None)
                         == "prompt_policy_integrity_failed" else "active_policy_decryption_failed")

    snapshot = None
    if record.kind == "promotion":
        run = db.scalar(select(TestRun).where(TestRun.id == record.source_test_run_id).options(load_only(
            TestRun.id, TestRun.prompt_snapshot_ciphertext, TestRun.prompt_policy_version_id, TestRun.prompt_version)))
        if run is None:
            codes.append("source_test_run_missing")
        else:
            try:
                crypto.decrypt_text(run.prompt_snapshot_ciphertext)
            except (ValueError, TypeError, AttributeError, UnicodeError):
                codes.append("source_prompt_decryption_failed")
            else:
                try:
                    snapshot = load_analysis_prompt(run, crypto)
                except (ValueError, TypeError, AttributeError):
                    codes.append("stored_prompt_metadata_mismatch")
    elif record.kind == "baseline":
        try:
            rules = _baseline_rules(expected)
        except (ValueError, TypeError, KeyError, AttributeError):
            codes.append("archived_rules_unavailable")
        else:
            policy = db.get(PromptPolicyVersion, policy_id)
            if policy is None:
                codes.append("approved_policy_version_missing")
            else:
                try:
                    snapshot = _build_snapshot(policy, crypto, rules=rules, **baseline_options)
                except (ValueError, TypeError, AttributeError):
                    codes.append("approved_prompt_reconstruction_failed")
    else:
        codes.append("production_record_kind_invalid")
    if snapshot is not None:
        if (any(getattr(snapshot, key, None) != value for key, value in expected.items())
                or snapshot.evidence_pipeline != document.get("evidence_pipeline")):
            codes.append("stored_prompt_metadata_mismatch")
    result["codes"] = list(dict.fromkeys(codes))
    if not result["codes"]:
        result.update(status="ok", codes=["production_prompt_ok"])
    return result


def _approved_editor_files(crypto, ciphertext, expected):
    """Verify the saved manifest against approval without loading it for execution."""
    try:
        snapshot = json.loads(crypto.decrypt_text(ciphertext))
        metadata = ("version", "profile_id", "profile_fingerprint", "instructions_hash", "implementation_hash")
        if any(snapshot[key] != expected[key] for key in metadata):
            return None
        manifest = snapshot["implementation"]
        files = manifest["files"]
        if (manifest.keys() != {"version", "files", "sha256"} or manifest["version"] != expected["version"]
                or not isinstance(files, dict) or not files):
            return None
        encoded = json.dumps({"version": manifest["version"], "files": files}, sort_keys=True, separators=(",", ":"))
        digest = hashlib.sha256(encoded.encode()).hexdigest()
        if digest == manifest["sha256"] == expected["implementation_hash"]:
            return files
    except (ValueError, TypeError, KeyError, AttributeError):
        pass
    return None


def _editor_artifact_difference(db, crypto, record, expected, current):
    from app.models import Analysis, EvidenceDisplayJob, TestRun

    saved = None
    source = None
    if record.source_test_run_id is not None:
        ciphertext = db.scalar(select(TestRun.display_editor_snapshot_ciphertext).where(TestRun.id == record.source_test_run_id))
        saved = _approved_editor_files(crypto, ciphertext, expected) if ciphertext else None
        if saved is not None:
            source = "approved_test"

    if saved is None:
        snapshots = db.scalars(select(EvidenceDisplayJob.snapshot_ciphertext).join(Analysis,
            Analysis.id == EvidenceDisplayJob.analysis_id).where(Analysis.production_configuration_id == record.id,
            Analysis.analysis_purpose == "production").limit(8))
        for ciphertext in snapshots:
            saved = _approved_editor_files(crypto, ciphertext, expected)
            if saved is not None:
                source = "production_history"
                break

    result = {"artifact_manifest_source": source}
    digest = expected.get("implementation_hash")
    if isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest):
        result["approved_implementation_hash"] = digest
    if saved is not None:
        different = {name for name in saved.keys() | current.keys() if saved.get(name) != current.get(name)}
        # Paths are sourced from the deployed manifest, never emitted from DB JSON.
        result.update(artifact_mismatch_count=len(different), artifact_files=sorted(different & current.keys()))
    return result


def _legacy_editor_checks(db, crypto):
    from app.models import VLLMProfile
    from app.services.agent_configuration import configuration_document
    from app.services.evidence_display_jobs_v4 import SUPPORTED_VERSIONS, capture_display_profile
    from app.services.evidence_editor import capture_editor_profile
    from app.services.prompt_snapshots import PromptSnapshotError, approved_production_record
    from app.services.vllm_profiles import profile_fingerprint

    record = approved_production_record(db)
    expected = record.snapshot_json.get("evidence_editor", {}) if record else {}
    roles = configuration_document(db)["assignments"]["production"]
    identifier = roles["evidence_editor_profile_id"] or roles["primary_profile_id"]
    profile = db.get(VLLMProfile, identifier) if identifier else None
    if expected.get("method") == "embedding" or not roles["evidence_editor_enabled"] or profile is None:
        return None
    try:
        capture_editor_profile(profile, db=db)
    except PromptSnapshotError:
        checks = {"approved_enabled": expected.get("enabled") is True,
                  "profile_matches": expected.get("profile_id") == profile.id,
                  "profile_settings_match": expected.get("profile_fingerprint") == profile_fingerprint(profile)}
        version = expected.get("version")
        if isinstance(version, str) and version in SUPPORTED_VERSIONS:
            checks["version"] = version
            try:
                actual = capture_display_profile(profile, version=version)
            except ValueError:
                checks["implementation_available"] = False
            else:
                checks["implementation_matches"] = expected.get("implementation_hash") == actual.implementation_hash
                checks["instructions_match"] = expected.get("instructions_hash") == actual.instructions_hash
                if not checks["implementation_matches"]:
                    checks.update(_editor_artifact_difference(db, crypto, record, expected, actual.implementation["files"]))
        return checks
    return None


def check_running_app(db, crypto, settings, result):
    from app.services.overview import overview_document
    from app.services.production_configurations import current_configuration
    from app.services.prompt_snapshots import PromptSnapshotError, approved_production_prompt
    from app.services.signature_explanations import SignatureExplanationError

    # Keep each success marker specific to a step run by the deployed code.
    codes = result["codes"]
    try:
        if approved_production_prompt(db, crypto) is None:
            raise PromptSnapshotError()
    except PromptSnapshotError:
        result.update(status="attention", codes=["approved_prompt_runtime_check_failed"])
        return

    stage = "production_configuration"
    try:
        current_configuration(db, crypto, settings)
        codes.append("production_configuration_ok")
        stage = "production_overview"
        overview_document(db, crypto, settings)
        codes.append("production_overview_ok")
        return
    except PromptSnapshotError:
        # The approved prompt check already passed in this same DB snapshot.
        try:
            checks = _legacy_editor_checks(db, crypto)
        except (ValueError, TypeError, KeyError, AttributeError, SQLAlchemyError):
            checks = None
        if checks is not None:
            result["evidence_editor_checks"] = checks
            codes.append("production_evidence_editor_invalid")
        else:
            codes.append(f"{stage}_prompt_error")
    except SignatureExplanationError:
        codes.append(f"{stage}_signature_explanations_invalid")
    except SQLAlchemyError as exc:
        error_code = getattr(getattr(exc, "orig", None), "sqlite_errorcode", None)
        readonly = isinstance(error_code, int) and (error_code & 0xff) == SQLITE_READONLY
        codes.append(f"{stage}_readonly_initialization_required" if readonly else f"{stage}_database_error")
    except (ValueError, TypeError, KeyError, AttributeError):
        codes.append(f"{stage}_invalid")
    result["status"] = "attention"


def main(settings=None):
    engine = None
    try:
        if settings is None:
            from app.config import get_settings
            settings = get_settings()
        from app.services.crypto import CryptoService
        crypto = CryptoService(settings.data_encryption_key, settings.encryption_key_version)
        engine = readonly_engine(settings.database_url)
        with Session(engine, autoflush=False) as db:
            # The app's SQLite bootstrap helpers skip BEGIN IMMEDIATE when a
            # deferred transaction is already open. The connection stays RO.
            db.connection().exec_driver_sql("BEGIN")
            result = diagnose(db, crypto)
            if result["status"] == "ok":
                check_running_app(db, crypto, settings, result)
    except Exception:
        # Exception values can contain paths, SQL parameters or decrypted text.
        result = {"diagnostic_version": DIAGNOSTIC_VERSION, "status": "attention", "codes": ["diagnostic_unavailable"]}
    finally:
        if engine is not None:
            engine.dispose()
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
