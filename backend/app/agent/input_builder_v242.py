"""Extend original-body evidence to multipart and unstructured text."""

import json
from dataclasses import replace

from . import input_builder_v241 as previous
from .body_context_v242 import MAX_CONTEXT_WINDOWS, context_windows, multipart_regions, quote_boundaries, text_regions
from .capture_separator_v1 import confirmed_capture_boundaries
from .evidence_source_policy_v239 import RULES_VERSION as SOURCE_POLICY_RULES_VERSION, catalog_for_source_policy
from .input_builder import ESTIMATED_CHARS_PER_TOKEN, PROMPT_SCHEMA_RESERVED_TOKENS, _serialize
from .multipart_fields_v242 import multipart_layout
from .source_blocks_v240 import build_source_catalog


INPUT_POLICY_VERSION = "agent-input-v7"
FIXED_RULES_VERSION = "waf-system-v2.42"
_WINDOW_NOTE = ("Read neighboring excerpts together as context. Cite each necessary source and link the related evidence "
                "when an interpretation needs both excerpts.")


def _align_quotes(raw, parsed, submitted_spans, regions, document, char_budget):
    baseline = document["evidence_candidates"]
    boundaries = quote_boundaries(raw, submitted_spans, regions, baseline["items"])
    if not boundaries:
        return "already_aligned"
    metadata = [item for item in baseline["items"] if item["field"] != "payload"]
    try:
        aligned = build_source_catalog(raw, submitted_spans, metadata, baseline["omitted"],
            decoding=document.get("decoded_payload_hints"), parsed=parsed, structural_boundaries=boundaries)
    except ValueError as exc:
        if exc.args != ("source_blocks_limit_exceeded",):
            raise
        return "source_limit_fallback"

    capture = confirmed_capture_boundaries(raw, parsed)
    if capture is not None:
        for item in aligned["items"]:
            if item["field"] == "payload":
                item["capture_segment"] = next(index for index, (start, end) in enumerate(capture.segments, 1)
                                               if start <= item["start"] < item["end"] <= end)
    aligned = catalog_for_source_policy(aligned, fixed_rules_version=SOURCE_POLICY_RULES_VERSION)
    if len(_serialize({**document, "evidence_candidates": aligned})) > char_budget:
        return "input_budget_fallback"
    document["evidence_candidates"] = aligned
    return "applied"


def _add_windows(document, windows, char_budget):
    if not windows:
        return "not_needed"
    context = {"note": _WINDOW_NOTE, "windows": []}
    slack = char_budget - len(_serialize({**document, "body_context_windows": context}))
    window_size = max(len(_serialize(window)) for window in windows) + 1
    count = min(len(windows), MAX_CONTEXT_WINDOWS, (slack + 1) // window_size)
    if count <= 0:
        return "input_budget_fallback"
    # Distribute the retained windows across the submitted body if constrained.
    context["windows"] = [windows[index * (len(windows) - 1) // max(1, count - 1)] for index in range(count)]
    document["body_context_windows"] = context
    return "applied" if count == len(windows) else "limited"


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
    layout = fitted.body_evidence_layout
    if layout is not None and layout.get("format") in {"form", "json"}:
        return replace(fitted, text=_serialize(document))

    multipart = multipart_layout(raw_payload, parsed)
    regions = multipart_regions(multipart) if multipart is not None else text_regions(raw_payload, parsed)
    if regions is None:
        return replace(fitted, text=_serialize(document))

    budget = fitted.estimated_input_token_budget * ESTIMATED_CHARS_PER_TOKEN
    spans = fitted.retained_payload_spans
    status = _align_quotes(raw_payload, parsed, spans, regions, document, budget)
    windows = context_windows(document["evidence_candidates"]["items"], spans, regions)
    diagnostics = {"format": "multipart" if multipart is not None else "generic", "status": status,
                   "context": _add_windows(document, windows, budget)}
    if multipart is not None:
        diagnostics["syntax"] = "complete" if multipart.complete else "partial"
    return replace(fitted, text=_serialize(document), body_evidence_layout=diagnostics)
