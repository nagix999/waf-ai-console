"""Select one grounded result only when independent review leaves no material blocker."""

from dataclasses import dataclass, replace

from .contracts import AgentVerdict
from .contracts_v227 import is_request_content
from .policy import Finalization, finalize_with_verifier, finalize_without_verifier
from .security_analysis_v234 import conflict_observed


POLICY_VERSION = "security-analysis-policy-v3"
_OBSERVATION_TRIGGERS = {"signature_not_exact", "true_positive_but_allowed", "false_positive_but_denied"}
_DIRECTION = {AgentVerdict.true_positive: "attack_request", AgentVerdict.false_positive: "normal_request"}
_TRANSPORT_ERRORS = {"model_timeout", "model_connection_error", "openai_timeout", "openai_connection_failed",
                     "vllm_timeout", "vllm_connection_failed"}
_TRANSPORT_EXCEPTIONS = {"ConnectError", "ConnectTimeout", "ReadTimeout", "WriteTimeout", "PoolTimeout", "TimeoutError"}
_INCOMPLETE = {"model_output_incomplete", "openai_output_incomplete", "vllm_output_incomplete"}


@dataclass(frozen=True)
class Resolution:
    finalization: Finalization
    reason: str
    adopted_role: str | None = None

    def trace(self):
        return {"policy_version": POLICY_VERSION, "reason": self.reason, "adopted_role": self.adopted_role}


def _eligible_failure(call):
    """Never consume partial model text or turn failed source repair into approval."""
    if call is None or call.output is not None:
        return False
    telemetry = call.telemetry
    retry = telemetry.get("evidence_grounding_retry", {})
    if (retry.get("requires_review") or retry.get("attempt_count", 1) != 1
            or any(record.get("rejected_evidence") for record in call.grounding_history)):
        return False
    summary = telemetry.get("error_summary") or {}
    code = summary.get("code")
    transport = code in _TRANSPORT_ERRORS or (not code and telemetry.get("exception_type") in _TRANSPORT_EXCEPTIONS)
    if code in _INCOMPLETE:
        if summary.get("provider_finish_reason") not in {"length", "max_tokens", "timeout"}:
            return False
    elif not transport and (code != "output_validation_failed" or call.error == "unexpected_agent_output_contract"):
        return False
    # A failed consistency/grounding check is not merely malformed JSON.
    for attempt in telemetry.get("output_validation_retry", {}).get("attempts", []):
        if attempt.get("deferred_source_support_issues"):
            return False
        for issue in attempt.get("validation_issues", []):
            if issue.get("type", "").startswith(("evidence_", "decisive_", "signature_support_",
                                                 "interpretation_", "decision_evidence_")):
                return False
    return True


def _contributed(item, role):
    return any(origin["role"] == role for origin in item["origins"])


def _blocker(winner, role, held, evidence, issues, omitted, threshold):
    if not (winner.output.confidence_score >= threshold):
        return "insufficient_confidence"
    for call in (winner, held):
        if not call:
            continue
        if call.output.input_truncated:
            return "input_truncated"
        if conflict_observed(call):
            return "interpretation_conflict"
        grounding = call.telemetry.get("evidence_grounding", {})
        if (grounding.get("rejected_count") != 0 or grounding.get("downgraded_to_inconclusive")
                or grounding.get("correction_requires_review")
                or call.telemetry.get("evidence_grounding_retry", {}).get("requires_review")
                or call.telemetry.get("evidence_relation_rejected_count")):
            return "grounding_unresolved"
    if omitted or any(issue.get("missing_condition_ko") for issue in issues):
        return "decision_condition_unresolved"
    direction = _DIRECTION[winner.output.verdict]
    if not any(_contributed(item, role) and item["supports"] == direction and is_request_content(item["field"])
               for item in evidence):
        return "no_directional_request_source"
    if held is not None:
        held_role = "verifier" if role == "primary" else "primary"
        if any(_contributed(item, held_role) and item["supports"] not in {"context", direction}
               for item in evidence):
            return "opposing_evidence"
    return None


def resolve_verdict(primary, verifier, reasons, threshold, evidence, issues, omitted):
    """Run only after successful Primary and the usual independent verification gate."""
    if not reasons:
        return Resolution(finalize_without_verifier(primary.output), "primary_only")

    completed = verifier is not None and verifier.succeeded
    other = verifier.output if completed else None
    failure = None
    if not completed:
        failure = (verifier.failure_id or verifier.error) if verifier else "verifier_not_executed"
    baseline = finalize_with_verifier(primary.output, other, reasons, verifier_failure=failure)
    if completed and baseline.agreement:
        return Resolution(baseline, "agreement")

    if not completed:
        if not set(reasons) <= _OBSERVATION_TRIGGERS or primary.output.verdict not in _DIRECTION:
            return Resolution(baseline, "required_review_incomplete")
        if not _eligible_failure(verifier):
            return Resolution(baseline, "unresolved_verifier_failure")
        winner, role, held = primary, "primary", None
    else:
        if primary.output.verdict in _DIRECTION and other.verdict in _DIRECTION:
            return Resolution(baseline, "opposite_verdicts")
        if primary.output.verdict == AgentVerdict.inconclusive:
            winner, role, held = verifier, "verifier", primary
            # A low score on an abstention says nothing about the selected verdict.
            allowed = _OBSERVATION_TRIGGERS | {"primary_inconclusive", "low_confidence"}
        else:
            winner, role, held = primary, "primary", verifier
            allowed = _OBSERVATION_TRIGGERS
        if not set(reasons) <= allowed:
            return Resolution(baseline, "required_review_unresolved")

    blocker = _blocker(winner, role, held, evidence, issues, omitted, threshold)
    if blocker:
        return Resolution(baseline, blocker)
    # Preserve the actual agreement, failure and trigger metadata. The selected
    # output owns the summary, signature comparison, risk and confidence together.
    return Resolution(replace(baseline, output=winner.output),
                      "other_role_abstained" if completed else "technical_verifier_failure", role)
