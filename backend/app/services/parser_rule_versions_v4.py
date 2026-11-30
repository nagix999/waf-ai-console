"""Encrypted collection-layout rules; earlier parser artifacts stay immutable.

New work may combine a stored line separator and an optional terminal marker.
Existing definitions remain unchanged inside a new bundle and execute through
their original interpretation. Saving a candidate never activates Production.
"""
from copy import deepcopy
import hashlib
import hmac
import json
from pathlib import Path

from . import parser_rule_versions_v3 as previous
from .parser_rule_versions import RuleSnapshotOptions, canonical, digest

RULE_ENGINE_VERSION = "vendor-payload-v4"
DOCUMENT_VERSION = "encrypted-parser-bundle-v3"
FALLBACK_ENGINES = previous.FALLBACK_ENGINES
RuntimeRuleSnapshot = previous.RuntimeRuleSnapshot


def rule_engine_artifact_hash():
    root = Path(__file__).parent
    files = (root / "parser_rule_versions_v4.py", root / "parser_rule_engine_v4.py",
             root.parent / "parser_rule_schemas_v3.py")
    return hashlib.sha256(b"\0".join([
        *(path.read_bytes() for path in files), previous.rule_engine_artifact_hash().encode(),
    ])).hexdigest()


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
    from .parser_rule_engine_v4 import validate_bundle
    if crypto is None:
        raise ParserVersionError("parser_rule_decryption_required")
    options = validate_rule_options(options)
    try:
        document = json.loads(crypto.decrypt_text(options["definition_ciphertext"]))
        if (not isinstance(document, dict) or set(document) != {"schema_version", "bundle", "fallback"}
                or document["schema_version"] != DOCUMENT_VERSION
                or not hmac.compare_digest(digest(document), options["definition_hash"])):
            raise ValueError()
        clean = validate_bundle(document["bundle"])
        if clean != document["bundle"] or len(clean["rules"]) != options["rule_count"]:
            raise ValueError()
        fallback = document["fallback"]
        if (not isinstance(fallback, dict)
                or set(fallback) != {"engine_version", "options", "content_hash"}
                or fallback["engine_version"] not in FALLBACK_ENGINES
                or not hmac.compare_digest(fallback["content_hash"],
                    definition_hash(fallback["engine_version"], fallback["options"]))):
            raise ValueError()
        return document
    except (KeyError, TypeError, ValueError, UnicodeError):
        raise ParserVersionError("parser_rule_snapshot_invalid") from None


def read_rule_bundle_definition(row, crypto):
    if row.engine_version != RULE_ENGINE_VERSION:
        return None
    from .parser_versions import ParserVersionError, definition_hash
    if not hmac.compare_digest(definition_hash(row.engine_version, row.options_json), row.content_hash):
        raise ParserVersionError("parser_definition_invalid")
    return decrypt_rule_document(row.options_json, crypto)["bundle"]


def read_any_rule_bundle(row, crypto):
    if row.engine_version == RULE_ENGINE_VERSION:
        return read_rule_bundle_definition(row, crypto)
    return previous.read_any_rule_bundle(row, crypto)


def baseline_document(row, crypto):
    if row.engine_version == RULE_ENGINE_VERSION:
        return decrypt_rule_document(row.options_json, crypto)
    document = previous.baseline_document(row, crypto)
    bundle = document["bundle"]
    if bundle is not None:
        # Only the bundle envelope changes. Never edit a previous rule or its
        # human confirmations while carrying it into an additive candidate.
        bundle = {**deepcopy(bundle), "schema_version": "vendor-parser-bundle-v3",
                  "selection_policy_version": "vendor-rule-selection-v3"}
    return {"schema_version": DOCUMENT_VERSION, "bundle": bundle,
            "fallback": deepcopy(document["fallback"])}


def merge_rule_bundle(definition, old_bundle):
    from .parser_rule_engine_v4 import validate_bundle
    from .parser_versions import ParserVersionError
    incoming = validate_bundle(definition)
    rules = {rule["rule_id"]: rule for rule in (old_bundle or {}).get("rules", [])}
    for rule in incoming["rules"]:
        existing = rules.get(rule["rule_id"])
        if existing and (
                existing["waf_vendor"].strip().casefold() != rule["waf_vendor"].strip().casefold()
                or rule != existing and rule["rule_version"] <= existing["rule_version"]):
            raise ParserVersionError("parser_rule_revision_conflict")
        rules[rule["rule_id"]] = rule
    return validate_bundle({**incoming, "rules": list(rules.values())})


def create_rule_bundle_version(db, crypto, definition, *, name, parent_id=None,
                              description=None, actor="admin"):
    from .parser_versions import (
        BASELINE_ID, ParserVersionError, create_version, ensure_parser_state, get_version,
    )
    state = ensure_parser_state(db)
    parent = get_version(db, parent_id or state.active_version_id or BASELINE_ID)
    baseline = baseline_document(parent, crypto)
    incoming = merge_rule_bundle(definition, baseline["bundle"])
    for rule in incoming["rules"]:
        proposal = rule["definition"]
        if proposal["schema_version"] in {"parser-rule-proposal-v2", "parser-rule-proposal-v3"}:
            confirmation = rule.get("format_confirmation", {})
            if (proposal["content_scope"] == "body_only" and confirmation.get("scope") is not True
                    or proposal["framing"]["kind"] != "none" and confirmation.get("framing") is not True):
                raise ParserVersionError("parser_format_confirmation_required", 422)
    document = {"schema_version": DOCUMENT_VERSION, "bundle": incoming, "fallback": baseline["fallback"]}
    options = {"definition_ciphertext": crypto.encrypt_text(canonical(document)),
               "definition_hash": digest(document), "engine_artifact_hash": rule_engine_artifact_hash(),
               "rule_count": len(incoming["rules"])}
    return create_version(db, crypto, name=name, engine_version=RULE_ENGINE_VERSION,
        options=options, parent_id=parent.id, description=description, actor=actor)


def bind_runtime(snapshot, crypto):
    return RuntimeRuleSnapshot(snapshot, decrypt_rule_document(snapshot["options"], crypto))


def apply_rule_snapshot(raw, snapshot, *, waf_vendor=None):
    from .parser_rule_engine_v4 import parse_rule_bundle
    from .parser_engine import parse_capture_payload
    from .parser_versions import ParserVersionError
    document = getattr(snapshot, "document", None)
    if document is None or not hmac.compare_digest(digest(document), snapshot["options"]["definition_hash"]):
        raise ParserVersionError("parser_rule_decryption_required")
    parsed = parse_rule_bundle(raw, document["bundle"], waf_vendor=waf_vendor)
    selection = parsed.get("capture_selection", {})
    if selection.get("status") != "generic_fallback":
        return parsed
    fallback = document["fallback"]
    result = parse_capture_payload(raw, fallback["engine_version"], fallback["options"], waf_vendor=waf_vendor)
    prior_selection = result.get("capture_selection")
    result["capture_selection"] = {**selection, "fallback_engine": fallback["engine_version"]}
    if prior_selection:
        result["capture_selection"]["fallback_selection"] = prior_selection
    return result
