"""Versioned payload normalization proposals, with server-owned confirmation.

The v1 contracts remain immutable. A proposal never grants permission to strip
framing or declare absent HTTP fields uncollected; the authenticated server
envelope records those separate human confirmations.
"""
from typing import Annotated, Literal

from pydantic import Field, StrictBool, StrictInt, field_validator, model_validator

from .parser_rule_schemas import (
    AllPredicates, AnyPredicates, CaptureOptions, ClosedModel, Extraction,
    MAX_RULES, RuleProposalV1, _label,
)

RULE_PROPOSAL_VERSION = "parser-rule-proposal-v2"
RULE_BUNDLE_VERSION = "vendor-parser-bundle-v2"
RULE_SELECTION_VERSION = "vendor-rule-selection-v2"
NORMALIZATION_VERSION = "payload-normalization-v1"
ContentScope = Literal["http_request", "http_partial", "body_only"]


class NoFraming(ClosedModel):
    kind: Literal["none"]


class TerminalMarker(ClosedModel):
    kind: Literal["terminal_marker"]
    value: str = Field(min_length=1, max_length=256)

    @field_validator("value")
    @classmethod
    def marker_valid(cls, value):
        if "\x00" in value:
            raise ValueError("parser_framing_marker_invalid")
        return value


class ReservedSeparator(ClosedModel):
    kind: Literal["reserved_separator"]
    value: Literal["/@/"]


FramingV2 = Annotated[NoFraming | TerminalMarker | ReservedSeparator,
                      Field(discriminator="kind")]


class FormatConfirmation(ClosedModel):
    scope: StrictBool = False
    framing: StrictBool = False


class RuleProposalV2(ClosedModel):
    schema_version: Literal["parser-rule-proposal-v2"]
    name: str = Field(min_length=1, max_length=120)
    content_scope: ContentScope
    framing: FramingV2
    match: AllPredicates | AnyPredicates
    extract: Extraction
    capture: CaptureOptions
    reason_ko: str = Field(max_length=2000)
    limitations_ko: str = Field(max_length=2000)
    _valid_name = field_validator("name")(_label)


class VendorRuleV2(ClosedModel):
    rule_id: str = Field(min_length=1, max_length=36)
    rule_version: StrictInt = Field(ge=1, le=2**31 - 1)
    waf_vendor: str = Field(min_length=1, max_length=120)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    definition: Annotated[RuleProposalV1 | RuleProposalV2,
                          Field(discriminator="schema_version")]
    format_confirmation: FormatConfirmation = Field(default_factory=FormatConfirmation)
    _valid_labels = field_validator("rule_id", "waf_vendor")(_label)

    @field_validator("name")
    @classmethod
    def optional_name(cls, value):
        return _label(value) if value is not None else value


class VendorRuleBundleV2(ClosedModel):
    schema_version: Literal["vendor-parser-bundle-v2"]
    selection_policy_version: Literal["vendor-rule-selection-v2"]
    rules: list[VendorRuleV2] = Field(min_length=1, max_length=MAX_RULES)

    @model_validator(mode="after")
    def unique_rule_ids(self):
        if len({rule.rule_id for rule in self.rules}) != len(self.rules):
            raise ValueError("parser_rule_id_duplicate")
        return self


RuleProposal = RuleProposalV2
VendorRule = VendorRuleV2
VendorRuleBundle = VendorRuleBundleV2
