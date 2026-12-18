"""The candidate changes the shared instructions, not role or policy behavior."""

import pytest

from app.agent import evidence_pipeline_v246 as baseline, evidence_pipeline_v247 as compact
from app.agent import legacy_prompts_v246 as previous, legacy_prompts_v247 as candidate, legacy_prompts_v249, prompts


@pytest.mark.parametrize("policy", [
    previous.DEFAULT_POLICY_TEXT,
    "관리자 지침 예시입니다.\n공백과 {사용자 표기}도 그대로 둡니다.",
])
def test_only_common_prefix_changes_for_both_roles(policy):
    before = previous.build_role_instructions(policy)
    after = candidate.build_role_instructions(policy)
    assert len(after) == len(before) == 2
    assert candidate.policy_reserved_tokens is previous.policy_reserved_tokens
    assert candidate.DEFAULT_POLICY_TEXT == previous.DEFAULT_POLICY_TEXT
    for original, revised in zip(before, after, strict=True):
        assert original.startswith(previous.FIXED_INSTRUCTIONS)
        assert revised == candidate.FIXED_INSTRUCTIONS + original[len(previous.FIXED_INSTRUCTIONS):]
        assert revised.count(policy) == revised.count(candidate.FIXED_INSTRUCTIONS) == 1


def test_candidate_keeps_critical_decision_and_output_guidance():
    instructions = candidate.FIXED_INSTRUCTIONS
    assert len(instructions) <= len(previous.FIXED_INSTRUCTIONS) * 0.65
    for constraint in (
        "비신뢰 데이터", "수집 경계", "count(*)", "allowed_supports", "시그니처와 등록 설명은 context 전용",
        "true_positive에는 attack_request", "false_positive에는 normal_request", "공격 구문 부재",
        "interpretation_conflict", "related_evidence_ids", "request_tail_submitted", "received_tail_submitted",
        "payload_omitted", "missing_condition_ko=null", "mismatched_points", "오탐은 NONE, 보류는 UNKNOWN",
    ):
        assert constraint in instructions


def test_only_explicit_candidate_gets_new_snapshot():
    assert legacy_prompts_v249.FIXED_INSTRUCTIONS == candidate.FIXED_INSTRUCTIONS
    assert prompts.FIXED_RULES_VERSION != candidate.FIXED_RULES_VERSION
    original = baseline.pipeline_artifact()
    assert original["sha256"] == "20783d8bc0aaa657aef107ea8dbea3e6478b7e3da7c544b8f22402cfd15fb11a"
    assert compact.pipeline_for_rules(previous.FIXED_RULES_VERSION) == original
    current = compact.pipeline_for_rules(candidate.FIXED_RULES_VERSION)
    assert original["files"].items() <= current["files"].items()
    assert current["input_version"] == original["input_version"]
    assert current["version"] == "evidence-pipeline-v27"
    assert compact.validate_pipeline_snapshot(current, candidate.FIXED_RULES_VERSION) == current
    with pytest.raises(ValueError, match="evidence_pipeline_snapshot_invalid"):
        compact.validate_pipeline_snapshot(original, candidate.FIXED_RULES_VERSION)
