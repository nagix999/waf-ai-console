"""Synthetic authoring-only header hints; no model or operational samples."""
import json

import pytest

from app.services import parser_authoring_guidance as guidance


def sample(text):
    return {"case_id": "synthetic", "raw_payload": text}


def request(separator="\r\n", *, body="private-body", tail=""):
    return separator.join(["POST /private-path HTTP/1.1", "Host: private-host.invalid",
        "X-Test: private-value", "", body]) + tail


def layout(separator, *, pointer=None, terminal=None, count=1):
    return {"json_pointer": pointer, "line_separator": separator, "terminal_marker": terminal,
        "observed_sample_count": count, "requires_confirmation": True}


@pytest.mark.parametrize("separator", ["\r\n", "\n"])
def test_actual_header_lines_are_explicit_without_guessing_body_tokens(separator):
    raw = request(separator, body=r"body#015#012literal\r\n /@/ not a separator")
    value = guidance.authoring_header_layout_hints([sample(raw)])
    assert value["version"] == "parser-authoring-structure-v3"
    assert value["collection_layouts"] == [layout(None)]
    assert value["raw_http_line_endings"] == {"actual": 1}


@pytest.mark.parametrize("separator", [r"\r\n", r"\n", "#015#012", "#012", "/@/",
    " /@/ ", "  #015#012 "])
def test_exact_literal_and_padded_boundaries_are_observed_without_echoing_values(separator):
    value = guidance.authoring_header_layout_hints([sample(request(separator))])
    assert value["collection_layouts"] == [layout(separator)]
    serialized = json.dumps(value)
    assert not any(secret in serialized for secret in ("private-path", "private-host", "private-value", "private-body", "POST"))
    assert "runtime_eligible" not in serialized and "format_confirmation" not in serialized


@pytest.mark.parametrize("separator, terminal", [("\r\n", "/@/"), (r"\r\n", "/@/"),
    ("#015#012", "/@/"), (" /@/ ", " /@/ ")])
def test_terminal_observation_preserves_exact_whitespace_and_remains_unconfirmed(separator, terminal):
    value = guidance.authoring_header_layout_hints([sample(request(separator, tail=terminal))])
    assert value["collection_layouts"] == [layout(None if separator == "\r\n" else separator, terminal=terminal)]


def test_json_layer_distinguishes_decoded_newlines_from_literal_backslashes():
    value = guidance.authoring_header_layout_hints([
        sample(json.dumps({"request": request("\r\n")})),
        sample(json.dumps({"request": request(r"\r\n")})),
        sample(json.dumps({"request": request(" /@/ ")})),
    ])
    assert value["collection_layouts"] == [layout(None, pointer="/request"),
        layout(r"\r\n", pointer="/request"), layout(" /@/ ", pointer="/request")]


@pytest.mark.parametrize("raw", [
    '------WebKitFormBoundaryabc#015#012Content-Disposition: form-data; name="junk"#015#012#015#012AAA',
    r"application body\r\nX-Test: literal",
    "body /@/ Host: value /@/ more",
    "POST /private-path HTTP/1.1 /@/ Host: private-host.invalid/@/X-Test: private-value/@//@/body",
])
def test_body_only_or_inconsistent_head_does_not_become_a_separator(raw):
    value = guidance.authoring_header_layout_hints([sample(raw)])
    assert value["collection_layouts"] == []


def test_body_only_terminal_is_a_candidate_not_a_claim_of_http_structure():
    value = guidance.authoring_header_layout_hints([sample("plain application body /@/")])
    assert value["collection_layouts"] == [layout(None, terminal="/@/")]
    assert value["raw_http_line_endings"] == {}


@pytest.mark.parametrize("separator, tail", [("\t/@/\t", ""), ("\t/@/ ", "")])
def test_schema_unsupported_control_padding_is_not_proposed(separator, tail):
    value = guidance.authoring_header_layout_hints([sample(request(separator, tail=tail))])
    assert value["collection_layouts"] == []


def test_supported_head_survives_an_unresolved_overlapping_suffix():
    raw = request(" /@/ ", tail="/@/")
    value = guidance.authoring_header_layout_hints([sample(raw)])
    assert value["collection_layouts"] == [layout(" /@/ ")]


def test_token_in_request_target_remains_a_literal_without_valid_header_boundaries():
    raw = "POST /private/@/path HTTP/1.1\r\nHost: fixture.invalid\r\n\r\nbody /@/ value"
    value = guidance.authoring_header_layout_hints([sample(raw)])
    assert value["collection_layouts"] == [layout(None)]


def test_nested_path_counts_preserve_mixed_format_observations():
    value = guidance.authoring_header_layout_hints([
        sample(json.dumps({"outer": {"request": request(r"\r\n")}})),
        sample(json.dumps({"outer": {"request": request(" /@/ ")}})),
        sample(json.dumps({"outer": {"request": request(r"\r\n")}})),
    ])
    assert value["collection_layouts"] == [layout(r"\r\n", pointer="/outer/request", count=2),
        layout(" /@/ ", pointer="/outer/request")]


def test_duplicate_json_key_does_not_produce_a_partial_extraction_hint():
    raw = '{"request":' + json.dumps(request(r"\r\n")) + ',"request":"other"}'
    assert guidance.authoring_header_layout_hints([sample(raw)])["collection_layouts"] == []


@pytest.mark.parametrize("samples", [None, [], [sample(None)], [sample("\ud800")],
    [sample("a")] * 101, [sample("a" * (guidance.MAX_SOURCE_BYTES + 1))]])
def test_admission_and_size_guards_are_preserved(samples):
    assert guidance.authoring_header_layout_hints(samples) is None


def test_bounded_json_paths_and_output_size_do_not_remove_confirmation(monkeypatch):
    class Budget:
        def check(self):
            pass

    monkeypatch.setattr(guidance, "_Budget", Budget)
    raw = json.dumps({f"request_{index}": request(" /@/ ") for index in range(20)})
    value = guidance.authoring_header_layout_hints([sample(raw)] * 2)
    assert value["truncated"] is True
    assert len(value["collection_layouts"]) == guidance.MAX_PATHS
    assert all(row["observed_sample_count"] == 2 and row["requires_confirmation"] for row in value["collection_layouts"])
    assert len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()) <= guidance.MAX_GUIDANCE_BYTES


def test_optional_timeout_never_emits_a_partly_observed_layout(monkeypatch):
    instances = []

    class Budget:
        def __init__(self):
            instances.append(self)
            self.expired = len(instances) == 2

        def check(self):
            if self.expired:
                raise guidance.ParserRuleError("parser_rule_time_limit")

    monkeypatch.setattr(guidance, "_Budget", Budget)
    value = guidance.authoring_header_layout_hints([sample(request(" /@/ "))])
    assert value["truncated"] is True
    assert value["collection_layouts"] == []


def test_previous_authoring_helper_is_not_reinterpreted():
    raw = request(r"\r\n")
    previous = guidance.authoring_layout_hints([sample(raw)])
    assert previous["version"] == "parser-authoring-structure-v2"
    assert previous["collection_layouts"] == []
    assert guidance.authoring_header_layout_hints([sample(raw)])["collection_layouts"] == [layout(r"\r\n")]
