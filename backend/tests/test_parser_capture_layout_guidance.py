"""Content-free layout observations, never runtime approval or expected labels."""
import json

import pytest

from app.services import parser_authoring_guidance as guidance


def sample(text):
    return {"case_id": "c1", "raw_payload": text}


def request(separator="#015#012", tail="/@/"):
    return separator.join(["POST /private-path HTTP/1.1", "Host: private-host.invalid", "", "private-body"]) + tail


@pytest.mark.parametrize("separator", ["#015#012", "#012", "/@/"])
def test_layout_hints_notice_known_literal_tokens_without_echoing_request_data(separator):
    value = guidance.authoring_layout_hints([sample(request(separator))])
    assert value["version"] == "parser-authoring-structure-v2"
    assert value["collection_layouts"] == [{"json_pointer": None, "line_separator": separator,
        "terminal_marker": "/@/", "observed_sample_count": 1, "requires_confirmation": True}]
    assert not any(secret in json.dumps(value) for secret in ("private-path", "private-host", "private-body", "POST"))


def test_layout_hints_json_wrapper_and_actual_newlines_are_not_conflated():
    value = guidance.authoring_layout_hints([sample(json.dumps({"request": request()})),
        sample(json.dumps({"request": request("\r\n")}))])
    assert value["collection_layouts"] == [
        {"json_pointer": "/request", "line_separator": "#015#012", "terminal_marker": "/@/",
            "observed_sample_count": 1, "requires_confirmation": True},
        {"json_pointer": "/request", "line_separator": None, "terminal_marker": "/@/",
            "observed_sample_count": 1, "requires_confirmation": True}]


def test_body_content_does_not_become_an_http_line_separator():
    raw = '------WebKitFormBoundaryabc#015#012Content-Disposition: form-data; name="junk"#015#012#015#012AAA/@/'
    value = guidance.authoring_layout_hints([sample(raw)])
    assert value["collection_layouts"] == [{"json_pointer": None, "line_separator": None,
        "terminal_marker": "/@/", "observed_sample_count": 1, "requires_confirmation": True}]
    assert value["raw_http_line_endings"] == {}


def test_plain_actual_http_does_not_guess_separator_from_body():
    raw = "POST /x HTTP/1.1\r\nHost: fixture.invalid\r\n\r\nbody#015#012text"
    assert guidance.authoring_layout_hints([sample(raw)])["collection_layouts"] == []


def test_duplicate_json_does_not_produce_a_partial_key_hint():
    raw = '{"request":' + json.dumps(request()) + ',"request":"different"}'
    assert guidance.authoring_layout_hints([sample(raw)])["collection_layouts"] == []


@pytest.mark.parametrize("samples", [None, [], [sample(None)], [sample("\ud800")], [sample("a")] * 101])
def test_bad_layout_observation_input_does_not_escape_existing_admission(samples):
    assert guidance.authoring_layout_hints(samples) is None


def test_layout_observations_retain_size_limit_and_per_path_counts(monkeypatch):
    # This test verifies counts/size, not wall-clock speed on a shared CI host.
    # The independent timeout case below keeps the production time guard intact.
    class Budget:
        def check(self):
            pass

    monkeypatch.setattr(guidance, "_Budget", Budget)
    payload = {f"request_{index}": request() for index in range(20)}
    value = guidance.authoring_layout_hints([sample(json.dumps(payload))] * 2)
    assert value["truncated"]
    assert len(value["collection_layouts"]) == guidance.MAX_PATHS
    assert value["collection_layouts"][0]["observed_sample_count"] == 2
    assert len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()) <= guidance.MAX_GUIDANCE_BYTES


def test_layout_observation_timeout_remains_optional_and_never_approves_framing(monkeypatch):
    instances = []

    class Budget:
        def __init__(self):
            instances.append(self)
            self.expired = len(instances) == 2

        def check(self):
            if self.expired:
                raise guidance.ParserRuleError("parser_rule_time_limit")

    monkeypatch.setattr(guidance, "_Budget", Budget)
    value = guidance.authoring_layout_hints([sample(request())])
    assert value["truncated"] is True
    assert value["collection_layouts"] == []
    assert value["version"] == "parser-authoring-structure-v2"


@pytest.mark.parametrize("code", ["parser_capture_layout_ambiguous", "parser_capture_layout_unrecognized", "parser_capture_layout_limit"])
def test_new_layout_errors_keep_actionable_content_free_feedback(code):
    from app.parser_rule_schemas_v3 import RuleProposalV3
    from app.services.parser_rule_engine import ParserRuleError
    from app.services.parser_workbench_diagnostics import output_error
    error = output_error(ParserRuleError(code), "rule_validation", RuleProposalV3)
    assert error.code == code
    assert error.issues == [{"field": "framing", "type": code}]
