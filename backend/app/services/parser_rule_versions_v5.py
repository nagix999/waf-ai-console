"""Vendor rule bundles with a pinned generic HTTP v4 fallback."""
from copy import deepcopy
import hashlib
import hmac
import json
from pathlib import Path

from . import parser_rule_versions_v4 as previous
from .parser_engine import PROTOCOL_ENGINE
from .parser_rule_engine_v3 import _confirmation
from .parser_rule_engine_v4 import validate_bundle
from .parser_rule_versions import RuleSnapshotOptions, RuntimeRuleSnapshot, canonical, digest

RULE_ENGINE_VERSION = "vendor-payload-v5"
DOCUMENT_VERSION = "encrypted-parser-bundle-v4"
SUPPORTED_BASELINES = frozenset({PROTOCOL_ENGINE, RULE_ENGINE_VERSION})

# The rule selector and source mapping are the same as v4. The verified
# document supplies the new fallback through the versioned parser facade.
apply_rule_snapshot = previous.apply_rule_snapshot


def rule_engine_artifact_hash():
    root = Path(__file__).parent
    return hashlib.sha256(b"\0".join((
        Path(__file__).read_bytes(),
        previous.rule_engine_artifact_hash().encode(),
        (root / "http_parser_v4.py").read_bytes(),
    ))).hexdigest()


def validate_rule_options(options):
    from .parser_versions import ParserVersionError

    try:
        clean = RuleSnapshotOptions.model_validate(options).model_dump()
        if not hmac.compare_digest(clean["engine_artifact_hash"], rule_engine_artifact_hash()):
            raise ValueError()
        return clean
    except (TypeError, ValueError, OSError):
        raise ParserVersionError("parser_definition_invalid") from None


def decrypt_rule_document(options, crypto):
    from .parser_versions import ParserVersionError, definition_hash

    if crypto is None:
        raise ParserVersionError("parser_rule_decryption_required")
    options = validate_rule_options(options)
    try:
        document = json.loads(crypto.decrypt_text(options["definition_ciphertext"]))
        if (not isinstance(document, dict) or set(document) != {"schema_version", "bundle", "fallback"}
                or document["schema_version"] != DOCUMENT_VERSION
                or not hmac.compare_digest(digest(document), options["definition_hash"])):
            raise ValueError()
        bundle = validate_bundle(document["bundle"])
        if bundle != document["bundle"] or len(bundle["rules"]) != options["rule_count"]:
            raise ValueError()
        fallback = document["fallback"]
        if (not isinstance(fallback, dict) or set(fallback) != {"engine_version", "options", "content_hash"}
                or fallback["engine_version"] != PROTOCOL_ENGINE
                or not hmac.compare_digest(fallback["content_hash"],
                    definition_hash(PROTOCOL_ENGINE, fallback["options"]))):
            raise ValueError()
        return document
    except (KeyError, TypeError, ValueError, UnicodeError):
        raise ParserVersionError("parser_rule_snapshot_invalid") from None


def baseline_document(row, crypto):
    """Read a verified parent with a nonrecursive HTTP v4 fallback."""
    from .parser_versions import ParserVersionError, definition_hash

    if row.engine_version not in SUPPORTED_BASELINES:
        raise ParserVersionError("parser_workbench_baseline_engine_unsupported", 422)
    if not hmac.compare_digest(definition_hash(row.engine_version, row.options_json), row.content_hash):
        raise ParserVersionError("parser_definition_invalid")
    if row.engine_version == RULE_ENGINE_VERSION:
        return decrypt_rule_document(row.options_json, crypto)
    return {"schema_version": DOCUMENT_VERSION, "bundle": None, "fallback": {
        "engine_version": PROTOCOL_ENGINE,
        "options": deepcopy(row.options_json),
        "content_hash": row.content_hash,
    }}


def read_any_rule_bundle(row, crypto):
    if row.engine_version == RULE_ENGINE_VERSION:
        return baseline_document(row, crypto)["bundle"]
    return previous.read_any_rule_bundle(row, crypto)


def candidate_document(bundle, baseline, crypto):
    """Use the finalized bundle supplied by workbench validation."""
    return {"schema_version": DOCUMENT_VERSION, "bundle": bundle,
            "fallback": baseline_document(baseline, crypto)["fallback"]}


def parse_candidate(raw, bundle, baseline, crypto, *, waf_vendor=None):
    document = candidate_document(bundle, baseline, crypto)
    snapshot = RuntimeRuleSnapshot({"options": {"definition_hash": digest(document)}}, document)
    return apply_rule_snapshot(raw, snapshot, waf_vendor=waf_vendor)


def create_rule_bundle_version(db, crypto, definition, *, name, parent_id=None,
                              description=None, actor="admin"):
    from .parser_versions import ParserVersionError, create_version, ensure_parser_state, get_version

    state = ensure_parser_state(db)
    parent = get_version(db, parent_id or state.active_version_id)
    baseline = baseline_document(parent, crypto)
    bundle = previous.merge_rule_bundle(definition, baseline["bundle"])
    if any(_confirmation(rule) for rule in bundle["rules"]):
        raise ParserVersionError("parser_format_confirmation_required", 422)
    document = {"schema_version": DOCUMENT_VERSION, "bundle": bundle, "fallback": baseline["fallback"]}
    options = {"definition_ciphertext": crypto.encrypt_text(canonical(document)),
               "definition_hash": digest(document), "engine_artifact_hash": rule_engine_artifact_hash(),
               "rule_count": len(bundle["rules"])}
    return create_version(db, crypto, name=name, engine_version=RULE_ENGINE_VERSION,
                          options=options, parent_id=parent.id, description=description, actor=actor)


def bind_runtime(snapshot, crypto):
    return RuntimeRuleSnapshot(snapshot, decrypt_rule_document(snapshot["options"], crypto))
