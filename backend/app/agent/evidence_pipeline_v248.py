"""Bind terminal marker exclusion to a separate execution snapshot."""

import hashlib
import hmac
import json
from pathlib import Path

from . import evidence_pipeline_v247 as previous
from .legacy_prompts_v248 import FIXED_RULES_VERSION as RULES_VERSION


RULES_VERSIONS = previous.RULES_VERSIONS | {RULES_VERSION}
VERSION = "evidence-pipeline-v28"
_FILES = (
    "evidence_pipeline_v248.py", "legacy_prompts_v248.py", "input_builder_v248.py", "../worker_v248.py",
    "../services/worker_runtime_v248.py", "../services/evidence_relation_dispatch_v248.py",
)


def pipeline_artifact():
    root = Path(__file__).parent
    files = dict(previous.pipeline_artifact()["files"])
    try:
        files.update({name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in _FILES})
    except OSError:
        raise ValueError("evidence_pipeline_unavailable") from None
    identity = {"version": VERSION, "input_version": "agent-input-v11",
                "source_catalog_version": "evidence-selection-v5",
                "relations_version": "evidence-relations-v2", "files": files}
    encoded = json.dumps(identity, sort_keys=True, separators=(",", ":"))
    return {**identity, "sha256": hashlib.sha256(encoded.encode()).hexdigest()}


def pipeline_for_rules(fixed_rules_version):
    return pipeline_artifact() if fixed_rules_version == RULES_VERSION else previous.pipeline_for_rules(fixed_rules_version)


def _canonical(document):
    return json.dumps(document, sort_keys=True, allow_nan=False, separators=(",", ":"))


def archived_display_manifest(expected, rules_version):
    """Reproduce the exact a73e7af manifest for reading already pinned executions.

    Only version_summary's timestamp presentation differed. The API now owns
    that conversion. Check the two reviewed file identities, all other files,
    all version labels and the full manifest digest. Never issue this variant
    to new tests or accept it for the new input policy.
    """
    path = "../services/signature_explanations.py"
    if (rules_version not in previous.RULES_VERSIONS or not expected
            or expected["files"].get(path) != "adc7e8e2319303d9bd9718c31d19da23ce4c60ec1f0dc52c3de3324819a13998"):
        return None
    archived = {key: value for key, value in expected.items() if key != "sha256"}
    archived["files"] = {**expected["files"], path: "0bfb7e5999f623821b6abf76a4e2e5dbaf69387e3893ab437616715aac5dda9e"}
    return {**archived, "sha256": hashlib.sha256(_canonical(archived).encode()).hexdigest()}


def validate_pipeline_snapshot(value, fixed_rules_version):
    if fixed_rules_version not in RULES_VERSIONS:
        return previous.validate_pipeline_snapshot(value, fixed_rules_version)
    expected = pipeline_for_rules(fixed_rules_version)
    try:
        actual = _canonical(value)
        if hmac.compare_digest(actual, _canonical(expected)):
            return expected
        archived = archived_display_manifest(expected, fixed_rules_version)
        if archived is not None and hmac.compare_digest(actual, _canonical(archived)):
            return archived
    except (TypeError, ValueError):
        pass
    raise ValueError("evidence_pipeline_snapshot_invalid")
