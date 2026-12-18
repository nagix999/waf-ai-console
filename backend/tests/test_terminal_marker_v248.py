"""Only synthetic captures. Both roles and repairs consume the same bounded catalog."""
from copy import deepcopy
import json

import pytest

from app.agent import evidence_pipeline_v248, input_builder_v245 as previous, input_builder_v248 as current
from app.agent.evidence import EvidenceSourceResolver
from app.services.http_parser_v6 import parse_http_payload
from test_source_units_v245 import payload_quotes


def test_new_input_policy_does_not_rewrite_previous_execution_snapshots():
    pipeline = evidence_pipeline_v248
    previous_artifact = pipeline.pipeline_for_rules("waf-system-v2.47")
    assert previous_artifact["sha256"] == "3c3aa16b0ad2d2a9532020d6dbf0021059996e91ffbd18855745dbcc0ea9e4e1"
    active = pipeline.pipeline_for_rules(current.FIXED_RULES_VERSION)
    assert active["input_version"] == current.INPUT_POLICY_VERSION == "agent-input-v11"
    assert pipeline.archived_display_manifest(active, current.FIXED_RULES_VERSION) is None
    with pytest.raises(ValueError, match="evidence_pipeline_snapshot_invalid"):
        pipeline.validate_pipeline_snapshot(previous_artifact, current.FIXED_RULES_VERSION)


def build(raw, *, context=32768, builder=current, decoding=None):
    parsed = parse_http_payload(raw)
    original = deepcopy(parsed)
    fitted = builder.build_agent_input({"payload": raw}, raw, parsed, context, 3072, decoding=decoding,
        evidence_selection=True, fixed_rules_version=builder.FIXED_RULES_VERSION)
    assert parsed == original
    assert fitted.original_payload_chars == len(raw)
    doc = json.loads(fitted.text)
    assert "payload" not in doc["event"]
    payload_quotes(raw, fitted, doc)
    return fitted, doc, "".join(x["excerpt"] for x in doc["evidence_candidates"]["items"] if x["field"] == "payload")


@pytest.mark.parametrize("content", [
    "/server-info",
    "GET /partial",
    "GET /files HTTP/1.1",
    "POST /cart HTTP/1.1\r\nHost: example.test\r\n\r\nusername=test",
    "POST /cart HTTP/1.1\r\nContent-Type: application/json\r\n\r\n" + '{"name":"테스트"}',
    '{"name":"테스트"}',
    "한글 본문",
    "-----boundary\r\nContent-Disposition: form-data; name=\"note\"\r\n\r\n" + "안" * 520,
])
@pytest.mark.parametrize("suffix", [" /@/", "\t/@/ \t\r\n", "   /@/  "])
def test_terminal_marker_does_not_depend_on_http_recognition(content, suffix):
    raw = content + suffix
    fitted, doc, submitted = build(raw)
    assert submitted == content
    assert "/@/" not in fitted.text
    assert fitted.body_evidence_layout["terminal_marker"] == "excluded"
    assert fitted.retained_payload_spans == ((0, len(content)),)
    assert not fitted.input_truncated
    assert doc["capture_context"] == {"received_payload_bytes": len(raw.encode()),
        "received_tail_submitted": False, "request_tail_submitted": True, "payload_omitted": False}
    resolver = EvidenceSourceResolver(raw, {}, submitted_payload_spans=fitted.retained_payload_spans)
    assert resolver.matches("payload", content) and not resolver.matches("payload", "/@/")


@pytest.mark.parametrize("raw", [
    "/server-info/@/", "/server-info/@/  \r\n", "GET /server-info/@/ HTTP/1.1",
    "GET /api?key=/@/", "GET /item/@/details HTTP/1.1", 'text /@/ value',
    '{"value":" /@/"}', '{"value":42}/@/', "username=value/@/",
    "POST /cart HTTP/1.1\r\nHost: example.test\r\n\r\nusername=value/@/",
    "prefix /@/ next", "prefix /@/suffix", "prefix /@/\r\nnext", r"prefix /@/\r\n",
    "prefix /%40/", "prefix /@/x", "a" * 496 + " /@/" + "b" * 510,
])
def test_attached_or_interior_token_is_preserved(raw):
    fit, doc, text = build(raw)
    old, before, before_text = build(raw, builder=previous)
    assert text == before_text == raw
    assert doc == {**before, "input_policy_version": "agent-input-v11"}
    assert fit.retained_payload_spans == old.retained_payload_spans


@pytest.mark.parametrize("separator", ["/@/", " /@/ ", r"\r\n", "#015#012", "#015#12"])
def test_confirmed_head_unchanged_and_only_final_standalone_token_removed(separator):
    parts = ("POST /reports/@/list HTTP/1.1", "Host: example.test", "Content-Type: application/json", "",
             '{"note":"keep /@/ here"}')
    raw = separator.join(parts) + " /@/"
    fit, doc, text = build(raw)
    assert text == "".join(parts)
    assert text.count("/@/") == 2
    assert doc["capture_boundary_context"]["excluded_capture_chars"] == len(raw) - len(text)
    assert fit.submitted_payload_chars == len(text)
    assert doc["generic_http_parser_hints"]["body_chars"] == len(parts[-1])


def test_empty_body_marker_parser_and_terminal_exclusion_do_not_overlap():
    head = "GET /resource HTTP/1.1\r\nHost: example.test\r\n\r\n"
    raw = head + '" /@/  '
    fit, doc, text = build(raw)
    assert text == head
    assert fit.retained_payload_spans == ((0, len(head)),)
    assert doc["capture_boundary_context"]["excluded_capture_chars"] == len(raw) - len(head)


def test_marker_only_capture_has_no_payload_source_or_fabricated_tail():
    fit, doc, text = build(" /@/ \r\n")
    assert not text and not fit.retained_payload_spans and fit.submitted_payload_chars == 0
    assert not doc["capture_context"]["request_tail_submitted"]
    assert not fit.input_truncated


def test_decoding_does_not_reintroduce_terminal_marker_and_same_text_elsewhere_stays():
    raw = "/server-info/@/ /@/"
    start = raw.index("/@/")
    first = {"start": start, "end": start + 3, "original": "/@/", "decoded": "kept"}
    last = {"start": start + 4, "end": len(raw), "original": "/@/", "decoded": "excluded"}
    crossing = {"start": start, "end": len(raw), "original": raw[start:], "decoded": "crossing"}
    fit, doc, text = build(raw, decoding={"decoder_version": "synthetic", "items": [first, last, crossing]})
    assert text == "/server-info/@/"
    assert doc["decoded_payload_hints"]["items"] == [first]
    assert doc["decoded_payload_hints"]["omitted_items"]
    assert fit.retained_payload_spans == ((0, start + 3),)


def test_budget_clipping_keeps_last_request_text_and_never_exposes_marker(monkeypatch):
    raw = "data " * 20000 + "last-value /@/  "
    def exhaust(*args, **kwargs):
        raise ValueError("source_blocks_limit_exceeded")
    monkeypatch.setattr(current, "build_source_catalog", exhaust)
    fit, doc, text = build(raw, context=9000)
    assert fit.input_truncated and doc["capture_context"]["payload_omitted"]
    assert doc["capture_context"]["request_tail_submitted"]
    assert fit.body_evidence_layout["quote_layout"] == "source_limit_fallback"
    assert text.endswith("last-value") and "/@/" not in fit.text
