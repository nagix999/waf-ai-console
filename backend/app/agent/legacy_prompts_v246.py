"""Pin output recovery to its own fixed-rules identity."""

from . import legacy_prompts_v245 as previous
from .legacy_prompts_v245 import (
    BASE_INSTRUCTIONS, DEFAULT_POLICY_NAME, DEFAULT_POLICY_TEXT, FIXED_INSTRUCTIONS,
    PRIMARY_INSTRUCTIONS, PRIMARY_ROLE, VERIFIER_INSTRUCTIONS, VERIFIER_ROLE,
    build_role_instructions, policy_reserved_tokens,
)


PROMPT_VERSION = "waf-judgment-v2.46"
FIXED_RULES_VERSION = "waf-system-v2.46"
V3_RULES_VERSIONS = previous.V3_RULES_VERSIONS | {FIXED_RULES_VERSION}
SEMANTIC_RULES_VERSIONS = previous.SEMANTIC_RULES_VERSIONS | {FIXED_RULES_VERSION}
