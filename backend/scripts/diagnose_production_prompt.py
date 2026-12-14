"""Read-only Production prompt diagnosis; prints no configuration contents.

Run in the existing API container, without copying or executing app.main:
docker compose -p waf-standalone exec -T api python -B - < backend/scripts/diagnose_production_prompt.py
"""

import hmac
import importlib
import json
from pathlib import Path
import re

from sqlalchemy import create_engine, event, select
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session, load_only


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

    result = {"diagnostic_version": 1, "status": "attention", "codes": []}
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
            pipeline.validate_pipeline_snapshot(saved, rules_version)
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
                    snapshot = _build_snapshot(policy, crypto, rules=rules)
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
            result = diagnose(db, crypto)
    except Exception:
        # Exception values can contain paths, SQL parameters or decrypted text.
        result = {"diagnostic_version": 1, "status": "attention", "codes": ["diagnostic_unavailable"]}
    finally:
        if engine is not None:
            engine.dispose()
    print(json.dumps(result, ensure_ascii=True, separators=(",", ":")))
    return 0 if result["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main())
