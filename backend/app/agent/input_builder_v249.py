"""Fit only the verified request, then publish positions in the original log."""
import json
from dataclasses import replace

from ..services.http_parser_v7 import parse_http_payload, read_request
from ..services.payload_decoding import decode_payload
from ..services.request_integrity import assess_request_integrity
from . import input_builder_v248 as previous
from .input_builder import ESTIMATED_CHARS_PER_TOKEN, PROMPT_SCHEMA_RESERVED_TOKENS, _serialize
from .input_builder_v238 import _received_payload_bytes
from .legacy_prompts_v249 import FIXED_RULES_VERSION


INPUT_POLICY_VERSION = "agent-input-v12"


def verified_offset(raw, parsed):
    partition = parsed.get("request_partition", {})
    if partition.get("status") not in {"separated", "metadata_only"}:
        return 0
    # A hint alone must never authorize removing an arbitrary part of the log.
    if parse_http_payload(raw) != parsed:
        raise ValueError("invalid_request_partition")
    return partition["metadata_span"][1]


def _shift_integrity(assessment, delta):
    if not assessment or not delta:
        return assessment
    issues = [{**finding, **{
        key: [[start + delta, end + delta] for start, end in finding[key]]
        for key in ("source_spans", "affected_spans")
    }} for finding in assessment["issues"]]
    return {**assessment, "issues": issues}


def request_integrity(raw, parsed, offset, *, version):
    if not offset:
        return assess_request_integrity(raw, parsed, version=version)
    request = raw[offset:]
    local = assess_request_integrity(request, read_request(request), version=version)
    return _shift_integrity(local, offset)


def _shift_items(items, delta):
    return [{**item, "start": item["start"] + delta, "end": item["end"] + delta}
            if item.get("field", "payload") == "payload" else item for item in items]


def decode_request(raw, offset):
    # Do not spend the decoder's scan and item limits on the device preamble.
    result = decode_payload(raw[offset:])
    return {**result, "items": _shift_items(result["items"], offset), "request_start": offset}


def _project(fitted, raw, offset):
    document = json.loads(fitted.text)
    document["input_policy_version"] = INPUT_POLICY_VERSION
    if not offset:
        return replace(fitted, text=_serialize(document))
    items = document["evidence_candidates"]["items"]
    document["evidence_candidates"]["items"] = _shift_items(items, offset)
    hints = document.get("decoded_payload_hints")
    if hints:
        hints["items"] = _shift_items(hints["items"], offset)
    integrity = _shift_integrity(fitted.request_integrity, offset)
    if integrity is not None:
        document["request_integrity"] = integrity
    document["capture_context"]["received_payload_bytes"] = _received_payload_bytes(raw)
    spans = tuple((start + offset, end + offset) for start, end in fitted.retained_payload_spans if end > start)
    diagnostics = {**(fitted.body_evidence_layout or {}),
                   "device_metadata": "excluded" if spans else "metadata_only"}
    return replace(fitted, text=_serialize(document), original_payload_chars=len(raw),
                   retained_payload_spans=spans, request_integrity=integrity, body_evidence_layout=diagnostics)


def build_agent_input(event, raw_payload, parsed, context_window, max_output_tokens, *,
                      decoding=None, prompt_reserved_tokens=PROMPT_SCHEMA_RESERVED_TOKENS,
                      evidence_selection=False, request_integrity=None, fixed_rules_version=None):
    if fixed_rules_version != FIXED_RULES_VERSION or not evidence_selection:
        raise ValueError("unsupported_candidate_input_contract")
    offset = verified_offset(raw_payload, parsed)
    request = raw_payload[offset:]
    view = read_request(request) if offset else parsed
    if offset and decoding is not None:
        kept = [item for item in decoding["items"] if offset <= item["start"] < item["end"] <= len(raw_payload)]
        decoding = {**decoding, "items": _shift_items(kept, -offset)}
    local_integrity = _shift_integrity(request_integrity, -offset)
    # Rebase before checking the final budget. Larger decimal offsets can
    # increase the serialized size. A refit must never fall back to the prefix.
    tokens = context_window - max_output_tokens - prompt_reserved_tokens
    budget = tokens * ESTIMATED_CHARS_PER_TOKEN
    reserve = 0
    for _ in range(3):
        fitted = previous.build_agent_input(event, request, view, context_window - reserve, max_output_tokens,
            decoding=decoding, prompt_reserved_tokens=prompt_reserved_tokens, evidence_selection=True,
            request_integrity=local_integrity, fixed_rules_version=previous.FIXED_RULES_VERSION)
        projected = _project(fitted, raw_payload, offset)
        overflow = len(projected.text) - budget
        if overflow <= 0:
            return replace(projected, estimated_input_token_budget=tokens)
        reserve += (overflow + 96) // ESTIMATED_CHARS_PER_TOKEN + 1
    raise ValueError("agent_context_budget_too_small")
