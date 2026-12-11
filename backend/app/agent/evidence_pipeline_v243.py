"""Bind the capture framing candidate to a separate execution snapshot."""
import hashlib
import hmac
import json
from pathlib import Path

from . import evidence_pipeline_v242 as previous
from .legacy_prompts_v243 import FIXED_RULES_VERSION as RULES_VERSION


RULES_VERSIONS = previous.RULES_VERSIONS | {RULES_VERSION}
VERSION = "evidence-pipeline-v23"
_FILES = (
    "evidence_pipeline_v243.py", "legacy_prompts_v243.py", "input_builder_v243.py", "capture_framing_v243.py",
    "../worker_v243.py", "../services/worker_runtime_v243.py", "../services/worker_concurrency_v243.py",
    "../services/worker_coordinator_v243.py", "../services/evidence_relation_dispatch_v243.py",
    "../services/http_parser.py", "../services/http_parser_v4.py", "../services/http_parser_v5.py",
    "../services/http_parser_v6.py", "../services/parser_engine_v1.py",
)


def pipeline_artifact():
    root = Path(__file__).parent
    files = dict(previous.pipeline_artifact()["files"])
    try:
        files.update({name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in _FILES})
    except OSError:
        raise ValueError("evidence_pipeline_unavailable") from None
    identity = {"version": VERSION, "input_version": "agent-input-v8",
                "source_catalog_version": "evidence-selection-v5",
                "relations_version": "evidence-relations-v2", "files": files}
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return {**identity, "sha256": hashlib.sha256(encoded.encode()).hexdigest()}


def pipeline_for_rules(fixed_rules_version):
    return pipeline_artifact() if fixed_rules_version == RULES_VERSION else previous.pipeline_for_rules(fixed_rules_version)


def validate_pipeline_snapshot(value, fixed_rules_version):
    if fixed_rules_version != RULES_VERSION:
        return previous.validate_pipeline_snapshot(value, fixed_rules_version)
    expected = pipeline_artifact()
    try:
        actual = json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))
        encoded = json.dumps(expected, sort_keys=True, allow_nan=False, separators=(",", ":"))
        if not hmac.compare_digest(actual, encoded):
            raise ValueError()
    except (TypeError, ValueError):
        raise ValueError("evidence_pipeline_snapshot_invalid") from None
    return expected
