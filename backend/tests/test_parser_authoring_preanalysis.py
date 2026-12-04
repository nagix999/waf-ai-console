"""Synthetic optional pre-LLM code/regex candidates; never runtime approval."""
import json
from types import SimpleNamespace

import pytest

from app.services import parser_authoring_preanalysis as analysis


def sample(raw, **changes):
    return {"case_id": "c001", "raw_payload": raw, "waf_vendor": "Synthetic", **changes}


def request(separator="\r\n", *, body="private body", headers=None, target="/sample?q=one"):
    return separator.join([f"POST {target} HTTP/1.1", *(headers or ["Host: fixture.invalid",
        "X-Custom: one", "X-Custom: two", "Range: bytes=0-2"]), "", body])


@pytest.mark.parametrize("separator", ["\r\n", "\n", r"\r\n", r"\n", " /@/ ", "/@/", "#015#012"])
@pytest.mark.parametrize("wrapped", [False, True])
def test_fixed_code_reads_fields_repeated_custom_headers_and_original_positions(separator, wrapped):
    raw = request(separator)
    if wrapped:
        raw = json.dumps({"request": raw}, ensure_ascii=False)
    value = analysis.authoring_preanalysis([sample(raw)])
    assert value["request_candidates_version"] == "parser-authoring-code-v1"
    assert value["code_inspected_sample_count"] == 1 and not value["code_truncated"]
    candidate = value["request_candidates"][0]
    assert candidate["json_pointer"] == ("/request" if wrapped else None)
    assert candidate["value_representation"] == ("decoded_json_string" if wrapped else "original_capture")
    assert candidate["fields"]["method"]["value"] == "POST"
    assert candidate["fields"]["request_target"]["value"] == "/sample?q=one"
    assert candidate["fields"]["path"]["value"] == "/sample"
    assert candidate["fields"]["http_version"]["value"] == "HTTP/1.1"
    assert [(row["name"], row["value"]) for row in candidate["headers"]] == [
        ("host", "fixture.invalid"), ("x-custom", "one"), ("x-custom", "two"), ("range", "bytes=0-2")]
    for field in candidate["fields"].values():
        for start, end in field["source_spans"]:
            assert 0 <= start < end <= len(raw)
    for row in candidate["headers"]:
        assert 0 <= row["source_spans"][0][0] < row["source_spans"][0][1] <= len(raw)
    assert "Host: fixture.invalid" == raw[slice(*candidate["headers"][0]["source_spans"][0])]
    assert candidate["requires_confirmation"] and candidate["source_spans_verified"]
    assert candidate["header_boundary_observed"]
    assert "private body" not in json.dumps(value)
    assert "format_confirmation" not in candidate and "runtime_eligible" not in candidate


def test_body_header_like_text_and_tokens_never_become_http_headers():
    raw = request(body='body\r\nAuthorization: not-a-header /@/ #015#012 Content-Type: not-a-header')
    value = analysis.authoring_preanalysis([sample(raw)])
    candidate = value["request_candidates"][0]
    assert [row["name"] for row in candidate["headers"]] == ["host", "x-custom", "x-custom", "range"]
    assert "not-a-header" not in json.dumps(value)
    multipart = '------SyntheticBoundary\r\nContent-Disposition: form-data; name="x"\r\n\r\nbody'
    assert analysis.authoring_preanalysis([sample(multipart)])["request_candidates"] == []


def test_different_samples_do_not_lend_each_other_separator_labels():
    samples = [sample(request(), case_id="actual"), sample(request(r"\r\n"), case_id="literal"),
               sample(request(" /@/ "), case_id="padded")]
    candidates = analysis.authoring_preanalysis(samples)["request_candidates"]
    assert [(item["case_id"], item["line_separator"]) for item in candidates] == [
        ("actual", None), ("literal", r"\r\n"), ("padded", " /@/ ")]


def test_padded_header_separator_is_read_even_when_a_different_suffix_is_not_supported():
    raw = request(" /@/ ") + "/@/"
    value = analysis.authoring_preanalysis([sample(raw)])
    candidate = value["request_candidates"][0]
    assert candidate["line_separator"] == " /@/ "
    assert candidate["headers"][0]["value"] == "fixture.invalid"
    assert raw.endswith("/@/")


def test_json_escaped_values_are_explicit_and_spans_use_original_character_tokens():
    raw = '{"request":"POST /sample HTTP/1.1\\r\\nX-Emoji: \\ud83d\\ude00\\r\\n\\r\\nbody"}'
    candidate = analysis.authoring_preanalysis([sample(raw)])["request_candidates"][0]
    assert candidate["headers"][0]["value"] == "😀"
    assert raw[slice(*candidate["headers"][0]["source_spans"][0])] == r"X-Emoji: \ud83d\ude00"
    assert candidate["value_representation"] == "decoded_json_string"


def test_missing_protocol_is_not_invented_and_incomplete_head_remains_explicit():
    value = analysis.authoring_preanalysis([sample("GET /partial\r\nHost: fixture.invalid")])
    candidate = value["request_candidates"][0]
    assert candidate["fields"]["method"]["value"] == "GET"
    assert "http_version" not in candidate["fields"]
    assert not candidate["header_boundary_observed"]


def test_unrecognized_header_line_is_reported_not_hidden_as_complete_parsing():
    raw = "GET /sample HTTP/1.1\r\nHost: fixture.invalid\r\nunrecognized line\r\n\r\nbody"
    candidate = analysis.authoring_preanalysis([sample(raw)])["request_candidates"][0]
    assert candidate["parse_status"] == "partial"
    assert candidate["warning_codes"] == ["header_line_not_recognized"]
    assert [row["name"] for row in candidate["headers"]] == ["host"]


def test_oversized_field_values_and_excess_headers_are_omitted_not_truncated_into_new_values(monkeypatch):
    from app.services import parser_authoring_guidance

    class Budget:
        def check(self):
            pass

    # This test checks omission semantics, not scheduler latency on a loaded
    # CI host. The independent timeout test retains the real fail-safe path.
    monkeypatch.setattr(analysis.reader, "_Budget", Budget)
    monkeypatch.setattr(parser_authoring_guidance, "_Budget", Budget)
    headers = ["Host: " + "x" * 800, *[f"X-Item-{index}: v{index}" for index in range(20)]]
    candidate = analysis.authoring_preanalysis([sample(request(headers=headers))])["request_candidates"][0]
    assert len(candidate["headers"]) == analysis.MAX_HEADERS
    assert candidate["headers_omitted"] == 9
    assert candidate["headers"][0]["value_omitted"] and "value" not in candidate["headers"][0]


@pytest.mark.parametrize("raw", [
    '{"request":"GET /first HTTP/1.1","request":"GET /second HTTP/1.1"}',
    "not HTTP\r\nHost: fixture.invalid", "body /@/ X-Name: literal",
    "message /tmp", 'message /tmp\r\nContent-Disposition: form-data; name="x"',
    "GET /path-without-protocol-or-header-context",
    "GET /plain#015#012Host: fixture.invalid",
    "GET /partial HTTP/1.1#015#012value without a header name",
])
def test_ambiguous_or_body_only_sources_do_not_get_made_up_fields(raw):
    assert analysis.authoring_preanalysis([sample(raw)])["request_candidates"] == []


@pytest.mark.parametrize("samples", [None, [], [sample(None)], [sample("\ud800")],
    [sample("x", role="holdout")], [sample("x", heldout_hidden=True)], [sample("x")] * 101])
def test_invalid_or_non_authoring_inputs_are_not_admitted(samples):
    assert analysis.authoring_preanalysis(samples) is None


def test_hint_byte_limit_and_candidate_count_never_remove_original_samples(monkeypatch):
    class Budget:
        def check(self):
            pass

    monkeypatch.setattr(analysis.reader, "_Budget", Budget)
    samples = [sample(request(), case_id=f"c{index:03d}") for index in range(30)]
    original = json.dumps(samples)
    value = analysis.authoring_preanalysis(samples)
    assert value["code_truncated"] and len(value["request_candidates"]) <= analysis.MAX_CANDIDATES
    assert len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()) <= analysis.MAX_ANALYSIS_BYTES
    assert json.dumps(samples) == original


def test_optional_code_candidates_can_be_omitted_without_removing_original_samples():
    from app.services.parser_workbench_jobs import _correction_payload
    samples = [sample(request())]
    payload = {"samples": samples, "format_observations": analysis.authoring_preanalysis(samples)}
    profile = SimpleNamespace(context_window=5000, max_output_tokens=754)
    rendered = json.loads(_correction_payload(profile, payload, "fixed instructions"))
    assert rendered["samples"] == samples
    assert "format_observations" not in rendered
    assert "format_observations" in payload


def test_optional_code_timeout_is_explicit_and_never_approves_or_removes_source(monkeypatch):
    class Expired:
        def check(self):
            raise analysis.reader.ParserRuleError("parser_rule_time_limit")

    monkeypatch.setattr(analysis.reader, "_Budget", Expired)
    samples = [sample(request())]
    original = json.dumps(samples)
    value = analysis.authoring_preanalysis(samples)
    assert value["code_truncated"] and value["code_inspected_sample_count"] == 0
    assert value["request_candidates"] == []
    assert json.dumps(samples) == original
