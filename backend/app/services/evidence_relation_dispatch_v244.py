"""Use the existing relation contract for compact multipart inputs."""

from ..agent.legacy_prompts_v244 import FIXED_RULES_VERSION
from . import evidence_relation_dispatch_v243 as previous


def _read_contract(result):
    policy = result.get("policy") if isinstance(result, dict) else None
    if isinstance(policy, dict) and policy.get("fixed_rules_version") == FIXED_RULES_VERSION:
        return {**result, "policy": {**policy, "fixed_rules_version": previous.FIXED_RULES_VERSION}}
    return result


def empty_relations(result):
    return previous.empty_relations(_read_contract(result))


def validate_saved_relations(value, result):
    return previous.validate_saved_relations(value, _read_contract(result))
