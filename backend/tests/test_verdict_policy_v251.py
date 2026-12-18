"""Decision matrix for conditional finalization. No model, data store or network."""
from dataclasses import replace

from pydantic import ValidationError
import pytest

from app.agent import evidence_pipeline_v250 as old, evidence_pipeline_v251 as candidate
from app.agent.contracts import AgentVerdict, ThreatSeverity, WAFAnalysisOutput
from app.agent.executor import AgentCallResult
from app.agent.verdict_policy_v251 import POLICY_VERSION, resolve_verdict
from app.result_contracts import ResultPolicy
from test_agent_openai import synthetic_output
from test_result_contract_v3 import result_fixture


TP, FP, HOLD = AgentVerdict.true_positive, AgentVerdict.false_positive, AgentVerdict.inconclusive
OBSERVATION = ["signature_not_exact"]


def call(verdict, *, score=.9, conflict=False):
    output = WAFAnalysisOutput.model_validate(synthetic_output())
    severity = {TP: ThreatSeverity.HIGH, FP: ThreatSeverity.NONE, HOLD: ThreatSeverity.UNKNOWN}[verdict]
    output = output.model_copy(update={"verdict": verdict, "confidence_score": score,
        "threat_analysis": output.threat_analysis.model_copy(update={"severity": severity})})
    return AgentCallResult(output, "run", "fixture", "completed", None, None,
                           {"evidence_grounding": {"rejected_count": 0}},
                           [{"assessment": {"interpretation_conflict": conflict}}])


def failure(code="model_output_incomplete", reason="length"):
    return AgentCallResult(None, "run", "fixture", "error", "failure", code,
                           {"error_summary": {"code": code, "provider_finish_reason": reason}})


def source(role="primary", direction="attack_request", field="payload"):
    return {"origins": [{"role": role}], "field": field, "supports": direction}


def choose(first, second, *, reasons=OBSERVATION, evidence=None, issues=(), omitted=0, threshold=.75):
    return resolve_verdict(first, second, reasons, threshold, [source()] if evidence is None else evidence,
                           issues, omitted)


@pytest.mark.parametrize("first,second,expected", [
    (TP, TP, TP), (FP, FP, FP), (HOLD, HOLD, HOLD), (TP, FP, HOLD), (FP, TP, HOLD),
    (TP, HOLD, TP), (HOLD, TP, TP), (FP, HOLD, FP), (HOLD, FP, FP),
])
def test_matrix(first, second, expected):
    winner = "verifier" if first == HOLD else "primary"
    refs = [source(winner, "attack_request" if expected == TP else "normal_request")]
    choice = choose(call(first, score=.35 if first == HOLD else .9), call(second), evidence=refs,
                    reasons=["primary_inconclusive", "low_confidence"] if first == HOLD else OBSERVATION)
    assert choice.finalization.output.verdict == expected
    assert choice.finalization.agreement is (first == second)
    assert choice.adopted_role == (winner if first != second and expected != HOLD else None)


def test_no_verification_is_distinct_from_missing_required_call():
    assert choose(call(TP), None, reasons=[]).finalization.output.verdict == TP
    assert choose(call(TP), None).finalization.output.verdict == HOLD


@pytest.mark.parametrize("trigger", [
    "low_confidence", "input_truncated", "input_integrity_requires_review",
    "evidence_grounding_failed", "interpretation_conflict", "unknown_future_trigger",
])
@pytest.mark.parametrize("second", [failure(), call(HOLD)])
def test_secondary_blockers_cannot_be_hidden_by_an_observation(trigger, second):
    assert choose(call(TP), second, reasons=OBSERVATION + [trigger]).finalization.output.verdict == HOLD


@pytest.mark.parametrize("trigger", [
    "signature_not_exact", "true_positive_but_allowed", "false_positive_but_denied",
])
@pytest.mark.parametrize("code", [
    "model_output_incomplete", "vllm_output_incomplete", "openai_output_incomplete",
    "model_timeout", "model_connection_error", "openai_timeout", "openai_connection_failed",
    "output_validation_failed",
])
def test_allowlisted_technical_failure_keeps_the_failure_visible(trigger, code):
    first = FP if trigger == "false_positive_but_denied" else TP
    choice = choose(call(first), failure(code), reasons=[trigger],
                    evidence=[source(direction="normal_request" if first == FP else "attack_request")])
    assert choice.finalization.output.verdict == first
    assert choice.adopted_role == "primary"
    assert choice.finalization.verifier_failure == "failure" and choice.finalization.agreement is False


@pytest.mark.parametrize("code,reason", [
    ("model_output_incomplete", None), ("model_output_incomplete", "content_filter"),
    ("openai_refusal", "length"), ("vllm_refusal", "length"), ("model_request_invalid", None),
    ("vllm_target_not_allowed", None), ("unknown", "stop"), ("model_http_4xx", None),
])
def test_unknown_errors_refusals_and_permission_failures_never_qualify(code, reason):
    assert choose(call(TP), failure(code, reason)).finalization.output.verdict == HOLD


@pytest.mark.parametrize("signals", [
    {"evidence_grounding_retry": {"attempt_count": 2}},
    {"evidence_grounding_retry": {"requires_review": True}},
    {"output_validation_retry": {"attempts": [{"deferred_source_support_issues": 1}]}},
    {"output_validation_retry": {"attempts": [{"validation_issues": [
        {"type": "decisive_verdict_requires_directional_content"}]}, {}]}},
])
def test_exhausted_repair_or_prior_semantic_error_blocks_technical_fallback(signals):
    failed = failure()
    failed.telemetry.update(signals)
    assert choose(call(TP), failed).finalization.output.verdict == HOLD


@pytest.mark.parametrize("field", ["signature", "extra_fields.signature_explanation", "event_id", "waf_action"])
def test_matching_direction_must_be_anchored_in_the_winning_roles_actual_request(field):
    for refs in ([], [source(field=field)], [source(role="verifier")], [source(direction="context")]):
        assert choose(call(TP), call(HOLD), evidence=refs).finalization.output.verdict == HOLD


@pytest.mark.parametrize("winner_is_primary", [True, False])
def test_both_roles_subject_to_grounding_conflict_and_missing_condition_guards(winner_is_primary):
    first, second = (call(TP), call(HOLD)) if winner_is_primary else (call(HOLD), call(TP))
    role = "primary" if winner_is_primary else "verifier"
    other = "verifier" if winner_is_primary else "primary"
    refs = [source(role)]
    for blocker in ({"omitted": 1}, {"issues": [{"missing_condition_ko": "확인할 조건"}]},
                    {"evidence": refs + [source(other, "normal_request")]}):
        assert choose(first, second, **{"evidence": refs, **blocker}).finalization.output.verdict == HOLD
    assert choose(first, second, evidence=refs + [source(other, "context")]).adopted_role == role
    for index in (0, 1):
        for signal in ("rejected_count", "downgraded_to_inconclusive", "correction_requires_review"):
            calls = [first, second]
            calls[index] = replace(calls[index], telemetry={"evidence_grounding": {"rejected_count": 0, signal: 1}})
            assert choose(*calls, evidence=refs).finalization.output.verdict == HOLD
        calls = [first, second]
        calls[index] = call(calls[index].output.verdict, conflict=True)
        assert choose(*calls, evidence=refs).finalization.output.verdict == HOLD
    assert choose(first, second, evidence=refs, threshold=.91).finalization.output.verdict == HOLD
    assert choose(first, second, evidence=refs, threshold=.90).adopted_role == role


def test_policy_flag_and_pipeline_are_version_bound():
    policy = result_fixture()["policy"]
    ResultPolicy.model_validate(policy)
    current = {**policy, "fixed_rules_version": candidate.RULES_VERSION, "verifier_policy_version": POLICY_VERSION,
               "disagreement_or_failure_becomes_inconclusive": False}
    ResultPolicy.model_validate(current)
    for value in ({**policy, "disagreement_or_failure_becomes_inconclusive": False},
                  {**current, "disagreement_or_failure_becomes_inconclusive": True},
                  {**current, "verifier_policy_version": "security-analysis-policy-v2"}):
        with pytest.raises(ValidationError):
            ResultPolicy.model_validate(value)
    baseline = old.pipeline_artifact()
    assert candidate.pipeline_for_rules(old.RULES_VERSION) == baseline
    manifest = candidate.pipeline_artifact()
    assert baseline["files"].items() < manifest["files"].items()
    assert "verdict_policy_v251.py" in manifest["files"]
    assert manifest["input_version"] == baseline["input_version"]
    with pytest.raises(ValueError):
        candidate.validate_pipeline_snapshot(baseline, candidate.RULES_VERSION)
