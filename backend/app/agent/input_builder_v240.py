"""Refine quote boundaries without changing the v2.39 submission ranges."""

import json
from dataclasses import replace

from . import input_builder_v239 as previous
from .capture_separator_v1 import confirmed_capture_boundaries
from .evidence_source_policy_v239 import catalog_for_source_policy
from .input_builder import ESTIMATED_CHARS_PER_TOKEN, PROMPT_SCHEMA_RESERVED_TOKENS, _serialize
from .source_blocks_v240 import build_source_catalog, request_boundaries

INPUT_POLICY_VERSION = "agent-input-v5"
FIXED_RULES_VERSION = "waf-system-v2.40"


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
    baseline = document["evidence_candidates"]
    boundaries = request_boundaries(raw_payload, parsed)
    if boundaries:
        metadata = [item for item in baseline["items"] if item["field"] != "payload"]
        try:
            structured = build_source_catalog(raw_payload, fitted.retained_payload_spans, metadata,
                baseline["omitted"], decoding=document.get("decoded_payload_hints"), parsed=parsed,
                structural_boundaries=boundaries)
        except ValueError as exc:
            if str(exc) != "source_blocks_limit_exceeded":
                raise
        else:
            layout = confirmed_capture_boundaries(raw_payload, parsed)
            if layout is not None:
                for item in structured["items"]:
                    if item["field"] == "payload":
                        item["capture_segment"] = next(index for index, (start, end) in enumerate(layout.segments, 1)
                                                       if start <= item["start"] < item["end"] <= end)
            document["evidence_candidates"] = catalog_for_source_policy(
                structured, fixed_rules_version=previous.FIXED_RULES_VERSION)
            text = _serialize(document)
            if len(text) <= fitted.estimated_input_token_budget * ESTIMATED_CHARS_PER_TOKEN:
                return replace(fitted, text=text)
            document["evidence_candidates"] = baseline
    # Extra source IDs must not take space away from the originally submitted
    # raw ranges, decoder hints, or integrity observations.
    return replace(fitted, text=_serialize(document))
