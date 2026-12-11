"""Add verified multipart context without widening quoted source spans."""

import json
from dataclasses import replace

from . import input_builder_v243 as previous
from .body_context_v242 import context_windows, text_regions
from .body_context_v244 import multipart_context_anchors, prioritize_text_windows
from .input_builder import ESTIMATED_CHARS_PER_TOKEN, PROMPT_SCHEMA_RESERVED_TOKENS, _serialize
from .multipart_fields_v242 import multipart_layout


FIXED_RULES_VERSION = "waf-system-v2.44"
INPUT_POLICY_VERSION = "agent-input-v9"
_CONTEXT_KEY = "body_context_windows"
_MULTIPART_NOTE = (
    "Use these references to read the original excerpts in context. Multipart complete describes the observed "
    "part boundary. Cite original sources needed to support each interpretation."
)


def _fit_entries(entries, room):
    kept = []
    for entry in entries:
        size = len(_serialize(entry)) + int(bool(kept))
        if size <= room:
            kept.append(entry)
            room -= size
    return kept, room


def _add_multipart_context(document, anchors, budget):
    if not anchors:
        return "not_needed", None
    baseline = document.get(_CONTEXT_KEY, {})
    context = {"note": _MULTIPART_NOTE, "windows": [], "multipart_parts": []}
    room = budget - len(_serialize({**document, _CONTEXT_KEY: context}))
    anchors_kept, room = _fit_entries(anchors, room)
    if not anchors_kept:
        return "input_budget_fallback", None
    context["multipart_parts"] = anchors_kept
    windows = baseline.get("windows", [])
    context["windows"], _ = _fit_entries(windows, room)
    document[_CONTEXT_KEY] = context
    return ("applied" if len(anchors_kept) == len(anchors) else "limited",
            "limited" if len(context["windows"]) < len(windows) else None)


def _prioritize_text_context(document, raw, parsed, spans):
    # Reconsider candidates only when the preceding pass had to select a subset.
    regions = text_regions(raw, parsed)
    if regions is None:
        return
    items = document["evidence_candidates"]["items"]
    context = document[_CONTEXT_KEY]
    windows = context_windows(items, spans, regions)
    # The prior budget was based on the largest candidate, so replacing windows
    # within the same count requires no additional budget.
    context["windows"] = prioritize_text_windows(raw, items, windows, len(context["windows"]))


def build_agent_input(event, raw_payload, parsed, context_window, max_output_tokens, *,
                      decoding=None, prompt_reserved_tokens=PROMPT_SCHEMA_RESERVED_TOKENS,
                      evidence_selection=False, request_integrity=None, fixed_rules_version=None):
    if fixed_rules_version != FIXED_RULES_VERSION or not evidence_selection:
        raise ValueError("unsupported_candidate_input_contract")
    baseline = previous.build_agent_input(event, raw_payload, parsed, context_window, max_output_tokens,
        decoding=decoding, prompt_reserved_tokens=prompt_reserved_tokens, evidence_selection=evidence_selection,
        request_integrity=request_integrity, fixed_rules_version=previous.FIXED_RULES_VERSION)
    document = json.loads(baseline.text)
    document["input_policy_version"] = INPUT_POLICY_VERSION
    diagnostics = baseline.body_evidence_layout or {}
    spans = baseline.retained_payload_spans
    budget = baseline.estimated_input_token_budget * ESTIMATED_CHARS_PER_TOKEN
    if diagnostics.get("format") == "multipart":
        parts = multipart_layout(raw_payload, parsed)
        items = document["evidence_candidates"]["items"]
        anchors = multipart_context_anchors(raw_payload, items, spans, parts) if parts else []
        state, window_state = _add_multipart_context(document, anchors, budget)
        diagnostics = {**diagnostics, "multipart_context": state}
        if window_state:
            diagnostics["context"] = window_state
    elif diagnostics.get("format") == "generic" and diagnostics.get("context") == "limited":
        _prioritize_text_context(document, raw_payload, parsed, spans)
    return replace(baseline, text=_serialize(document), body_evidence_layout=diagnostics or None)
