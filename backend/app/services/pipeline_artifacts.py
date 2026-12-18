"""Reuse checked implementation manifests during one admission or worker job."""

import hmac
import json
from contextlib import contextmanager
from contextvars import ContextVar


_artifacts: ContextVar[dict[str, str | None] | None] = ContextVar("pipeline_artifacts", default=None)


@contextmanager
def pipeline_artifact_scope():
    # A job always starts with a fresh read of its pinned implementation.
    # Only the canonical, content-free artifact is retained in this scope.
    token = _artifacts.set({})
    try:
        yield
    finally:
        _artifacts.reset(token)


def _canonical(value):
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":"))


def _current_document(artifacts, rules_version):
    from ..agent.evidence_pipeline_v250 import pipeline_for_rules

    if rules_version not in artifacts:
        current = pipeline_for_rules(rules_version)
        artifacts[rules_version] = _canonical(current) if current is not None else None
    return artifacts[rules_version]


def current_pipeline_artifact(rules_version):
    from ..agent.evidence_pipeline_v250 import pipeline_for_rules

    artifacts = _artifacts.get()
    if artifacts is None:
        return pipeline_for_rules(rules_version)
    document = _current_document(artifacts, rules_version)
    return json.loads(document) if document is not None else None


def verify_pipeline_artifact(snapshot, rules_version):
    from ..agent.evidence_pipeline_v248 import archived_display_manifest
    from ..agent.evidence_pipeline_v250 import validate_pipeline_snapshot

    artifacts = _artifacts.get()
    if artifacts is None:
        validate_pipeline_snapshot(snapshot, rules_version)
        return
    expected = _current_document(artifacts, rules_version)
    if expected is None and snapshot is None:
        return
    try:
        actual = _canonical(snapshot)
        if expected is not None:
            if hmac.compare_digest(actual, expected):
                return
            # Reuse the same immutable file set for the display-only release.
            archived = archived_display_manifest(json.loads(expected), rules_version)
            if archived is not None and hmac.compare_digest(actual, _canonical(archived)):
                return
    except (TypeError, ValueError):
        pass
    raise ValueError("evidence_pipeline_snapshot_invalid")
