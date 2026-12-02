"""Provider schema 11 is narrower than the unchanged runtime/manual DSL."""
from copy import deepcopy
import json

import pytest
from pydantic import ValidationError

from app.parser_rule_schemas_v3 import RuleProposalV3
from app.services.parser_generation_schemas import (
    JsonCompatibleRuleGeneration, RegexRuleGeneration, assemble,
    generation_profile, schema_descriptor,
)
from app.services.provider_options import strict_json_schema
from test_parser_authoring_match_contract import proposal


def wire_value(*, pointer=None, scope="http_request"):
    value = proposal()
    value.update(schema_version="parser-rule-generation-v1", content_scope=scope)
    value["match"] = {"kind": "regex_match", "pattern": r"^[A-Z]+ "} if pointer is None else {
        "all": [{"kind": "json_string_exists", "json_pointer": pointer}]}
    if pointer is not None:
        value["extract"] = {"kind": "json_string", "json_pointer": pointer}
    return value


@pytest.mark.parametrize("model", [RegexRuleGeneration, JsonCompatibleRuleGeneration])
def test_provider_schema_has_no_literal_prefix_or_marker_primitive(model):
    schema = strict_json_schema(model.model_json_schema())
    encoded = json.dumps(schema)
    assert "starts_with" not in encoded and "marker_pair_exists" not in encoded
    assert "between_markers" not in encoded
    assert "regex_match" in encoded and "regex_capture" in encoded
    assert schema["additionalProperties"] is False
    assert schema_descriptor("regex" if model is RegexRuleGeneration else "json_or_raw")["schema_hash"]
    if model is RegexRuleGeneration:
        assert '"all":' not in encoded and '"any":' not in encoded
    else:
        for name in ("AllNativePredicates", "AnyNativePredicates"):
            choices = schema["$defs"][name]["properties"]["all" if name.startswith("All") else "any"]["items"]["oneOf"]
            assert {item["$ref"].rsplit("/", 1)[-1] for item in choices} == {"JsonStringExists", "JsonEquals"}


@pytest.mark.parametrize("model", [RegexRuleGeneration, JsonCompatibleRuleGeneration])
@pytest.mark.parametrize("match", [
    {"all": [{"kind": "starts_with", "value": "GET "}, {"kind": "starts_with", "value": "POST "}]},
    {"any": [{"kind": "starts_with", "value": "GET "}, {"kind": "starts_with", "value": "POST "}]},
    {"all": [{"kind": "regex_match", "pattern": "^GET "}, {"kind": "regex_match", "pattern": "^POST "}]},
    {"kind": "marker_pair_exists", "start_marker": "GET", "end_marker": "HTTP/1.1", "start_anchor": "line_start"},
])
def test_disallowed_provider_choices_are_rejected_without_rewriting(model, match):
    value = wire_value(); value["match"] = deepcopy(match)
    with pytest.raises(ValidationError):
        model.model_validate(value)
    assert value["match"] == match
    # Historical rules and manual edits still have the full V3 DSL.
    if "all" in match or "any" in match:
        old = proposal(); old["match"] = deepcopy(match)
        assert RuleProposalV3.model_validate(old)


@pytest.mark.parametrize("pointer", ["", "/request", "/nested/a~1b/~0value"])
@pytest.mark.parametrize("scope", ["http_request", "http_partial", "body_only"])
def test_json_root_nested_and_wrapped_body_can_be_assembled_without_pointer_changes(pointer, scope):
    value = wire_value(pointer=pointer, scope=scope)
    wire = JsonCompatibleRuleGeneration.model_validate(value)
    result = assemble(wire).model_dump(mode="json")
    assert result["schema_version"] == "parser-rule-proposal-v3"
    assert result["extract"]["json_pointer"] == pointer
    assert wire.model_dump(mode="json") == value


def test_json_native_combinations_and_raw_business_body_remain_available():
    value = wire_value(scope="body_only")
    wire = JsonCompatibleRuleGeneration.model_validate(value)
    result = assemble(wire).model_dump(mode="json")
    assert result["extract"] == {"kind": "raw_payload"}
    assert result["match"] == {"all": [value["match"]]}
    value["match"] = {"any": [{"kind": "json_string_exists", "json_pointer": "/payload"},
        {"kind": "json_equals", "json_pointer": "/format", "value": "synthetic"}]}
    assert assemble(JsonCompatibleRuleGeneration.model_validate(value)).match.model_dump() == value["match"]


@pytest.mark.parametrize("raw,expected", [
    ("GET /synthetic HTTP/1.1\r\nHost: fixture.invalid\r\n\r\n", "regex"),
    ("synthetic wrapping GET / HTTP/1.1", "regex"),
    ('{"message":"business data"}', "json_or_raw"),
    ('{"request":"GET / HTTP/1.1", "other":"POST / HTTP/1.1"}', "json_or_raw"),
    ('"wrapped body"', "json_or_raw"), ('{"incomplete":', "json_or_raw"),
    ('{"duplicate":1,"duplicate":2}', "json_or_raw"),
])
def test_schema_route_is_compatibility_not_a_wrapper_or_first_pointer_decision(raw, expected):
    assert generation_profile([{"raw_payload": raw}]) == expected
