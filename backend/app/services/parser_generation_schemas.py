"""Contract 11 provider-only schemas, explicitly assembled into runtime V3.

The runtime DSL and manual editor remain unchanged. JSON-compatible inputs keep
the raw option: parsing JSON is not proof that it is a collection wrapper.
"""
from copy import deepcopy
import json
from typing import Annotated, Literal

from pydantic import Field, field_validator

from ..parser_rule_schemas import (
    CaptureOptions, ClosedModel, JsonEquals, JsonString, JsonStringExists,
    MAX_PREDICATES, RawPayload, RegexCapture, RegexMatch, _label,
)
from ..parser_rule_schemas_v3 import ContentScope, FramingV3, RuleProposalV3
from . import parser_workbench as common
from .provider_options import strict_json_schema

GENERATION_SCHEMA_POLICY = {"version": "parser-regex-generation-v1"}
WIRE_VERSION = "parser-rule-generation-v1"
NativePredicate = Annotated[JsonStringExists | JsonEquals, Field(discriminator="kind")]


class AllNativePredicates(ClosedModel):
    all: list[NativePredicate] = Field(min_length=1, max_length=MAX_PREDICATES)


class AnyNativePredicates(ClosedModel):
    any: list[NativePredicate] = Field(min_length=1, max_length=MAX_PREDICATES)


class RegexRuleGeneration(ClosedModel):
    schema_version: Literal["parser-rule-generation-v1"]
    name: str = Field(min_length=1, max_length=120)
    content_scope: ContentScope
    framing: FramingV3
    match: RegexMatch
    extract: Annotated[RawPayload | RegexCapture, Field(discriminator="kind")]
    capture: CaptureOptions
    reason_ko: str = Field(max_length=2000)
    limitations_ko: str = Field(max_length=2000)
    _valid_name = field_validator("name")(_label)


class JsonCompatibleRuleGeneration(RegexRuleGeneration):
    # Combinations remain available for genuine JSON key/value predicates.
    # Regex always stays a single condition, including uncertain JSON/text.
    match: RegexMatch | AllNativePredicates | AnyNativePredicates
    extract: Annotated[RawPayload | JsonString | RegexCapture, Field(discriminator="kind")]


MODELS = {"regex": RegexRuleGeneration, "json_or_raw": JsonCompatibleRuleGeneration}
GENERATION_INSTRUCTIONS = r"""
이번 출력은 실행 규칙이 아닌 parser-rule-generation-v1 생성 전용 JSON이다. 제공된 출력 스키마만 따른다.
regex 프로필의 match는 {"kind":"regex_match","pattern":"..."} 한 개이며 all/any/starts_with/marker_pair를 출력하지 않는다.
json_or_raw 프로필은 JSON 키 조건 조합도 허용하지만 JSON 문법만으로 수집 포장이라 단정하지 않는다. 업무 JSON 본문은 raw_payload로 보존한다. 실제 문자열 포장이 확인될 때만 json_string으로 추출하며 빈 json_pointer는 루트 문자열이다. 여러 후보가 있으면 첫 키를 임의로 고르지 않는다.
텍스트 포장의 요청 구간은 필요할 때 regex_capture의 request 캡처 하나로 찾는다. 메서드나 HTTP 버전을 포장 표식으로 취급하지 않는다. RE2와 기존 원문/수집 범위/사람 확인 조건을 유지한다.
피드백의 previous_rule과 match_repair.previous_rule은 과거 실행용 V3 형식이다. 그 match의 all/any를 출력 형식으로 복사하지 말고 이번 생성 스키마로 교정한다.
"""


def generation_profile(samples):
    """A syntax-compatible route, never a claim about the input's semantics.

    Non-JSON text needs no JSON-pointer operations. Any JSON document, a root
    string or a plausible but incomplete JSON capture keeps the raw/JSON choice.
    Invalid/duplicate-key JSON is still admitted raw and checked by the reader.
    """
    for sample in samples:
        raw = sample["raw_payload"]
        try:
            json.loads(raw)
        except (ValueError, RecursionError):
            if raw.lstrip().startswith(("{", "[", '"')):
                return "json_or_raw"
        else:
            return "json_or_raw"
    return "regex"


def schema_descriptor(profile):
    return {**GENERATION_SCHEMA_POLICY, "profile": profile,
        "schema_hash": common.digest(strict_json_schema(MODELS[profile].model_json_schema()))}


def assemble(value):
    """Translate a validated wire object without inventing matching conditions."""
    result = deepcopy(value.model_dump(mode="json"))
    result["schema_version"] = "parser-rule-proposal-v3"
    if result["match"].get("kind") == "regex_match":
        result["match"] = {"all": [result["match"]]}
    return RuleProposalV3.model_validate(result)
