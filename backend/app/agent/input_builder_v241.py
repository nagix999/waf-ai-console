"""Use verified body field boundaries within the v2.40 submission budget."""

import json
from dataclasses import dataclass

from . import input_builder_v240 as previous
from .body_fields_v241 import body_layout
from .capture_separator_v1 import confirmed_capture_boundaries
from .evidence_source_policy_v239 import RULES_VERSION as SOURCE_POLICY_RULES_VERSION, catalog_for_source_policy
from .input_builder import AgentInput, ESTIMATED_CHARS_PER_TOKEN, PROMPT_SCHEMA_RESERVED_TOKENS, _serialize
from .source_blocks_v240 import build_source_catalog
from .source_blocks_v241 import body_boundaries


INPUT_POLICY_VERSION = "agent-input-v6"
FIXED_RULES_VERSION = "waf-system-v2.41"


@dataclass(frozen=True)
class BodyEvidenceInput(AgentInput):
    body_evidence_layout: dict[str, str] | None = None


def _fit_body_catalog(raw, parsed, submitted_spans, document, char_budget):
    layout = body_layout(raw, parsed)
    if layout is None:
        return _serialize(document), {"status": "unrecognized"}

    baseline = document["evidence_candidates"]
    boundaries = body_boundaries(raw, submitted_spans, layout, baseline["items"])
    diagnostics = {"format": layout.format, "syntax": "complete" if layout.complete else "partial",
                   "status": "already_aligned"}
    if not boundaries:
        return _serialize(document), diagnostics

    metadata = [item for item in baseline["items"] if item["field"] != "payload"]
    try:
        structured = build_source_catalog(raw, submitted_spans, metadata, baseline["omitted"],
            decoding=document.get("decoded_payload_hints"), parsed=parsed, structural_boundaries=boundaries)
    except ValueError as exc:
        if exc.args != ("source_blocks_limit_exceeded",):
            raise
        diagnostics["status"] = "source_limit_fallback"
        return _serialize(document), diagnostics

    capture = confirmed_capture_boundaries(raw, parsed)
    if capture is not None:
        for item in structured["items"]:
            if item["field"] == "payload":
                item["capture_segment"] = next(index for index, (start, end) in enumerate(capture.segments, 1)
                                               if start <= item["start"] < item["end"] <= end)
    structured = catalog_for_source_policy(structured, fixed_rules_version=SOURCE_POLICY_RULES_VERSION)
    text = _serialize({**document, "evidence_candidates": structured})
    if len(text) <= char_budget:
        diagnostics["status"] = "applied"
        return text, diagnostics
    diagnostics["status"] = "input_budget_fallback"
    return _serialize(document), diagnostics


def build_agent_input(event, raw_payload, parsed, context_window, max_output_tokens, *,
                      decoding=None, prompt_reserved_tokens=PROMPT_SCHEMA_RESERVED_TOKENS,
                      evidence_selection=False, request_integrity=None, fixed_rules_version=None):
    if fixed_rules_version != FIXED_RULES_VERSION:
        raise ValueError("unsupported_candidate_input_contract")
    fitted = previous.build_agent_input(event, raw_payload, parsed, context_window, max_output_tokens,
        decoding=decoding, prompt_reserved_tokens=prompt_reserved_tokens,
        evidence_selection=evidence_selection, request_integrity=request_integrity,
        fixed_rules_version=previous.FIXED_RULES_VERSION)
    document = json.loads(fitted.text)
    document["input_policy_version"] = INPUT_POLICY_VERSION
    text, diagnostics = _fit_body_catalog(raw_payload, parsed, fitted.retained_payload_spans, document,
        fitted.estimated_input_token_budget * ESTIMATED_CHARS_PER_TOKEN)
    return BodyEvidenceInput(text=text, input_truncated=fitted.input_truncated,
        original_payload_chars=fitted.original_payload_chars, submitted_payload_chars=fitted.submitted_payload_chars,
        estimated_input_token_budget=fitted.estimated_input_token_budget,
        retained_payload_spans=fitted.retained_payload_spans, request_integrity=fitted.request_integrity,
        body_evidence_layout=diagnostics)
