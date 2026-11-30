"""Capture-layout proposals without changing historical rule contracts.

Layout tokens describe a human-confirmed capture representation. They never
authorize arbitrary substitution or grant the model collection-scope approval.
"""
from typing import Annotated, Literal
import unicodedata

from pydantic import Field, StrictInt, field_validator, model_validator

from .parser_rule_schemas import (
    AllPredicates, AnyPredicates, CaptureOptions, ClosedModel, Extraction,
    MAX_RULES, RuleProposalV1, _label,
)
from .parser_rule_schemas_v2 import (
    ContentScope, FormatConfirmation, NoFraming, NORMALIZATION_VERSION,
    ReservedSeparator, RuleProposalV2, TerminalMarker,
)

RULE_PROPOSAL_VERSION = "parser-rule-proposal-v3"
RULE_BUNDLE_VERSION = "vendor-parser-bundle-v3"
RULE_SELECTION_VERSION = "vendor-rule-selection-v3"


class CaptureLayout(ClosedModel):
    kind: Literal["capture_layout"]
    line_separator: str | None = Field(default=None, min_length=1, max_length=64)
    terminal_marker: str | None = Field(default=None, min_length=1, max_length=256)

    @field_validator("line_separator", "terminal_marker")
    @classmethod
    def literal_token(cls, value):
        if value is not None and (not value.strip() or any(
                unicodedata.category(char) in {"Cc", "Cs", "Zl", "Zp"} for char in value)):
            raise ValueError("parser_capture_layout_token_invalid")
        return value

    @model_validator(mode="after")
    def distinct_roles(self):
        line, terminal = self.line_separator, self.terminal_marker
        if line is None and terminal is None:
            raise ValueError("parser_capture_layout_empty")
        # The same reserved token may intentionally serve both roles. Different
        # overlapping tokens would make a suffix contain an incomplete boundary.
        if line and terminal and line != terminal and (line in terminal or terminal in line):
            raise ValueError("parser_capture_layout_tokens_ambiguous")
        return self


FramingV3 = Annotated[NoFraming | TerminalMarker | ReservedSeparator | CaptureLayout,
                      Field(discriminator="kind")]


class RuleProposalV3(ClosedModel):
    schema_version: Literal["parser-rule-proposal-v3"]
    name: str = Field(min_length=1, max_length=120)
    content_scope: ContentScope
    framing: FramingV3
    match: AllPredicates | AnyPredicates
    extract: Extraction
    capture: CaptureOptions
    reason_ko: str = Field(max_length=2000)
    limitations_ko: str = Field(max_length=2000)
    _valid_name = field_validator("name")(_label)


class VendorRuleV3(ClosedModel):
    rule_id: str = Field(min_length=1, max_length=36)
    rule_version: StrictInt = Field(ge=1, le=2**31 - 1)
    waf_vendor: str = Field(min_length=1, max_length=120)
    name: str | None = Field(default=None, min_length=1, max_length=120)
    definition: Annotated[RuleProposalV1 | RuleProposalV2 | RuleProposalV3,
                          Field(discriminator="schema_version")]
    format_confirmation: FormatConfirmation = Field(default_factory=FormatConfirmation)
    _valid_labels = field_validator("rule_id", "waf_vendor")(_label)

    @field_validator("name")
    @classmethod
    def optional_name(cls, value):
        return _label(value) if value is not None else value


class VendorRuleBundleV3(ClosedModel):
    schema_version: Literal["vendor-parser-bundle-v3"]
    selection_policy_version: Literal["vendor-rule-selection-v3"]
    rules: list[VendorRuleV3] = Field(min_length=1, max_length=MAX_RULES)

    @model_validator(mode="after")
    def unique_rule_ids(self):
        if len({rule.rule_id for rule in self.rules}) != len(self.rules):
            raise ValueError("parser_rule_id_duplicate")
        return self


RuleProposal = RuleProposalV3
VendorRule = VendorRuleV3
VendorRuleBundle = VendorRuleBundleV3
