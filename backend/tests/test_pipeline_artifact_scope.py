"""Scoped reuse of public manifests without cached approval of saved input."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from threading import Barrier, Lock
from types import SimpleNamespace

from cryptography.fernet import Fernet
import pytest

from app.agent import evidence_pipeline, evidence_pipeline_v245
from app.services.crypto import CryptoService
from app.services.pipeline_artifacts import (
    current_pipeline_artifact,
    pipeline_artifact_scope,
    verify_pipeline_artifact,
)
from app.services.prompt_snapshots import PromptSnapshot, PromptSnapshotError, load_analysis_prompt


CURRENT = "waf-system-v2.45"
HISTORICAL = "waf-system-v2.20"
SOURCE_FILE = (Path(evidence_pipeline.__file__).parent / "source_blocks.py").resolve()


def count_artifact_reads(monkeypatch):
    original = Path.read_bytes
    observed = []
    lock = Lock()

    def read_bytes(path):
        if path.resolve() == SOURCE_FILE:
            with lock:
                observed.append(path)
        return original(path)

    monkeypatch.setattr(Path, "read_bytes", read_bytes)
    return observed


def simulate_drift(monkeypatch):
    original = Path.read_bytes

    def read_bytes(path):
        value = original(path)
        return value + b"\n# synthetic scoped-manifest drift\n" if path.resolve() == SOURCE_FILE else value

    monkeypatch.setattr(Path, "read_bytes", read_bytes)


def synthetic_prompt():
    crypto = CryptoService(Fernet.generate_key().decode("ascii"), "synthetic-scope-key")
    primary, verifier = "합성 Primary 지침", "합성 Verifier 지침"
    instructions_hash = hashlib.sha256(json.dumps(
        [primary, verifier], ensure_ascii=False, separators=(",", ":")
    ).encode()).hexdigest()
    value = {
        "schema_version": 2,
        "policy_version_id": "00000000-0000-0000-0000-000000000001",
        "policy_version_number": 1,
        "policy_hash": "a" * 64,
        "prompt_version": "synthetic-scoped-prompt/policy-1",
        "fixed_rules_version": CURRENT,
        "fixed_rules_hash": "b" * 64,
        "instructions_hash": instructions_hash,
        "primary_instructions": primary,
        "verifier_instructions": verifier,
        "reserved_tokens": 8192,
        "selection_origin": "enqueue",
        "evidence_pipeline": evidence_pipeline_v245.pipeline_for_rules(CURRENT),
    }
    snapshot = PromptSnapshot.model_validate(value)
    row = SimpleNamespace(
        prompt_policy_version_id=snapshot.policy_version_id,
        prompt_version=snapshot.prompt_version,
        prompt_snapshot_ciphertext=crypto.encrypt_text(snapshot.model_dump_json()),
    )
    return crypto, row, value


def test_scope_reuses_real_manifest_once_per_version_and_returns_deep_fresh_values(monkeypatch):
    expected = {version: evidence_pipeline_v245.pipeline_for_rules(version)
                for version in (CURRENT, HISTORICAL)}
    reads = count_artifact_reads(monkeypatch)
    with pipeline_artifact_scope():
        for version in (CURRENT, HISTORICAL):
            first = current_pipeline_artifact(version)
            assert first == expected[version]
            verify_pipeline_artifact(deepcopy(first), version)
            first["files"].clear()
            first["sha256"] = "0" * 64
            again = current_pipeline_artifact(version)
            assert again == expected[version]
            verify_pipeline_artifact(again, version)
    assert len(reads) == 2


@pytest.mark.parametrize("damage", ["missing", "digest", "files", "extra", "other_version", "nan"])
def test_cached_expected_manifest_never_approves_a_different_snapshot(damage):
    with pipeline_artifact_scope():
        expected = current_pipeline_artifact(CURRENT)
        verify_pipeline_artifact(expected, CURRENT)
        altered = deepcopy(expected)
        if damage == "missing":
            altered = None
        elif damage == "digest":
            altered["sha256"] = "0" * 64
        elif damage == "files":
            altered["files"].pop(next(iter(altered["files"])))
        elif damage == "extra":
            altered["untrusted"] = "SYNTHETIC_DO_NOT_ECHO"
        elif damage == "other_version":
            altered = current_pipeline_artifact(HISTORICAL)
        else:
            altered["untrusted"] = float("nan")
        with pytest.raises(ValueError, match="^evidence_pipeline_snapshot_invalid$") as failure:
            verify_pipeline_artifact(altered, CURRENT)
        assert "SYNTHETIC_DO_NOT_ECHO" not in str(failure.value)
        verify_pipeline_artifact(expected, CURRENT)


def test_scope_still_compares_canonical_json_independent_of_key_order():
    with pipeline_artifact_scope():
        expected = current_pipeline_artifact(CURRENT)
        reordered = dict(reversed(list(expected.items())))
        reordered["files"] = dict(reversed(list(expected["files"].items())))
        verify_pipeline_artifact(reordered, CURRENT)


def test_no_scope_keeps_archived_fresh_read_and_drift_detection(monkeypatch):
    reads = count_artifact_reads(monkeypatch)
    before = current_pipeline_artifact(CURRENT)
    assert current_pipeline_artifact(CURRENT) == before
    assert len(reads) == 2
    simulate_drift(monkeypatch)
    with pytest.raises(ValueError, match="^evidence_pipeline_snapshot_invalid$"):
        verify_pipeline_artifact(before, CURRENT)


def test_new_scope_detects_changed_file_bytes_without_stat_or_source_file_changes(monkeypatch):
    with pipeline_artifact_scope():
        before = current_pipeline_artifact(CURRENT)
    simulate_drift(monkeypatch)
    with pipeline_artifact_scope():
        after = current_pipeline_artifact(CURRENT)
        assert after["sha256"] != before["sha256"]
        assert after["files"]["source_blocks.py"] != before["files"]["source_blocks.py"]
        with pytest.raises(ValueError, match="^evidence_pipeline_snapshot_invalid$"):
            verify_pipeline_artifact(before, CURRENT)
        verify_pipeline_artifact(after, CURRENT)


def test_nested_scope_has_fresh_manifest_then_restores_parent_scope(monkeypatch):
    reads = count_artifact_reads(monkeypatch)
    with pipeline_artifact_scope():
        parent = current_pipeline_artifact(CURRENT)
        simulate_drift(monkeypatch)
        with pipeline_artifact_scope():
            child = current_pipeline_artifact(CURRENT)
            assert child != parent
            with pytest.raises(ValueError, match="^evidence_pipeline_snapshot_invalid$"):
                verify_pipeline_artifact(parent, CURRENT)
        assert current_pipeline_artifact(CURRENT) == parent
    with pipeline_artifact_scope():
        assert current_pipeline_artifact(CURRENT) == child
    assert len(reads) == 3


def test_decorated_calls_have_independent_scope_and_exception_resets_it(monkeypatch):
    reads = count_artifact_reads(monkeypatch)

    @pipeline_artifact_scope()
    def inspect(*, fail=False):
        first = current_pipeline_artifact(CURRENT)
        assert current_pipeline_artifact(CURRENT) == first
        if fail:
            raise RuntimeError("synthetic operation failed")
        return first

    before = inspect()
    with pytest.raises(RuntimeError, match="^synthetic operation failed$"):
        inspect(fail=True)
    simulate_drift(monkeypatch)
    assert inspect() != before
    assert len(reads) == 3
    # A completed decorator must not leave its cached manifest in this caller.
    current_pipeline_artifact(CURRENT)
    assert len(reads) == 4


def test_failed_file_read_is_not_cached_and_diagnostic_never_exposes_exception(monkeypatch):
    original = Path.read_bytes

    def unavailable(path):
        if path.resolve() == SOURCE_FILE:
            raise OSError("SYNTHETIC_PRIVATE_PATH_MUST_NOT_LEAK")
        return original(path)

    with pipeline_artifact_scope():
        with monkeypatch.context() as patch:
            patch.setattr(Path, "read_bytes", unavailable)
            with pytest.raises(ValueError, match="^evidence_pipeline_unavailable$") as failure:
                current_pipeline_artifact(CURRENT)
            assert "SYNTHETIC_PRIVATE_PATH" not in str(failure.value)
        restored = current_pipeline_artifact(CURRENT)
        verify_pipeline_artifact(restored, CURRENT)


@pytest.mark.parametrize("rules", [None, "waf-system-v2.19", "unknown"])
def test_non_manifest_rules_keep_archived_none_only_contract(rules):
    with pipeline_artifact_scope():
        assert current_pipeline_artifact(rules) is None
        assert verify_pipeline_artifact(None, rules) is None
        with pytest.raises(ValueError, match="^evidence_pipeline_snapshot_invalid$"):
            verify_pipeline_artifact({"files": {}}, rules)


def test_concurrent_thread_scopes_do_not_share_expected_artifacts(monkeypatch):
    reads = count_artifact_reads(monkeypatch)
    ready = Barrier(2)

    def inspect():
        with pipeline_artifact_scope():
            ready.wait(timeout=5)
            artifact = current_pipeline_artifact(CURRENT)
            assert current_pipeline_artifact(CURRENT) == artifact
            return artifact

    with ThreadPoolExecutor(max_workers=2) as pool:
        first, second = list(pool.map(lambda _index: inspect(), range(2)))
    assert first == second
    assert len(reads) == 2


def test_real_prompt_loading_reuses_artifacts_but_detects_drift_in_next_scope(monkeypatch):
    crypto, row, _value = synthetic_prompt()
    reads = count_artifact_reads(monkeypatch)
    with pipeline_artifact_scope():
        first = load_analysis_prompt(row, crypto)
        assert load_analysis_prompt(row, crypto) == first
        assert len(reads) == 1
    simulate_drift(monkeypatch)
    with pipeline_artifact_scope():
        with pytest.raises(PromptSnapshotError, match="^prompt_snapshot_invalid$"):
            load_analysis_prompt(row, crypto)
    assert len(reads) == 2


@pytest.mark.parametrize("damage", ["ciphertext", "policy_binding", "version_binding", "instructions", "manifest"])
def test_real_prompt_cache_never_skips_ciphertext_or_row_binding_validation(damage):
    crypto, row, value = synthetic_prompt()
    with pipeline_artifact_scope():
        load_analysis_prompt(row, crypto)
        if damage == "ciphertext":
            row.prompt_snapshot_ciphertext = "SYNTHETIC_INVALID_CIPHERTEXT"
        elif damage == "policy_binding":
            row.prompt_policy_version_id = "00000000-0000-0000-0000-000000000002"
        elif damage == "version_binding":
            row.prompt_version = "different-saved-prompt-version"
        else:
            changed = deepcopy(value)
            if damage == "instructions":
                changed["primary_instructions"] += " 변경된 합성 지침"
            else:
                changed["evidence_pipeline"]["files"].clear()
            row.prompt_snapshot_ciphertext = crypto.encrypt_text(json.dumps(changed, ensure_ascii=False))
        with pytest.raises(PromptSnapshotError, match="^prompt_snapshot_invalid$"):
            load_analysis_prompt(row, crypto)
