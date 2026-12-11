"""Use the existing relation reader for structured body evidence candidates."""
from ..agent.legacy_prompts_v241 import FIXED_RULES_VERSION
from . import evidence_relation_dispatch_v240 as legacy


def _read_contract(result):
    policy = result.get("policy") if isinstance(result, dict) else None
    if isinstance(policy, dict) and policy.get("fixed_rules_version") == FIXED_RULES_VERSION:
        return {**result, "policy": {**policy, "fixed_rules_version": legacy.FIXED_RULES_VERSION}}
    return result


def empty_relations(result):
    return legacy.empty_relations(_read_contract(result))


def validate_saved_relations(value, result):
    return legacy.validate_saved_relations(value, _read_contract(result))
