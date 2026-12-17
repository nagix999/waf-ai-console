"""Bounded recovery in the existing provider, concurrency and retry loop."""

from contextlib import AsyncExitStack
from dataclasses import replace
from time import monotonic
from typing import Any, Callable, Mapping

import httpx
from pydantic import BaseModel

from .executor_v238 import (
    AgentCallResult, VLLMProfile, WAFAnalysisOutput, OUTPUT_VALIDATION_MAX_ATTEMPTS,
    CONFLICT_REPAIR_VERSION, DECISION_REVIEW_VERSION, EDITOR_SECONDS, EDITOR_TOKENS,
    EvidenceAssessmentOutput, EvidenceCorrectionOutput, EvidenceDecisionReviewOutput,
    EvidenceEditorOutput, EvidenceSelectionCorrectionOutput, EvidenceSelectionOutput,
    INCOMPLETE_FINISH_REASONS, OUTPUT_RETRY_VERSION, OUTPUT_VALIDATION_FAILURE_CODE,
    REFERENCE_NORMALIZATION_VERSION, ResultEditorOutput, SCHEMA_GUIDANCE_VERSION,
    STRUCTURED_JSON_VERSION, SecurityAnalysisOutput, SecurityAnalysisOutputV216,
    SecurityAnalysisOutputV238, SemanticAssessmentOutput, _OpenAICompletionTransport,
    _VLLMEgressTransport, _attempt_telemetry, _jsonable, _retry_instructions, _retry_kind,
    _validate_attempt_limit, _validate_decision_review_mode, _validate_source_support_defer,
    correction_input, framework_version, generation_options, provider_name,
)
from .output_recovery_v246 import RecoveryCodec, signature_instructions

OUTPUT_RETRY_RECOVERY_VERSION = "structured-output-repair-v16"


async def execute_structured_agent(*, concurrency_engine=None,
                                   defer_source_support_validation: bool = False, **kwargs) -> AgentCallResult:
    _validate_source_support_defer(
        defer_source_support_validation, kwargs.get("output_model", WAFAnalysisOutput),
        kwargs.get("structured_output_recovery", False))
    _validate_decision_review_mode(
        kwargs.get("output_model", WAFAnalysisOutput),
        kwargs.get("output_validation_max_attempts", OUTPUT_VALIDATION_MAX_ATTEMPTS),
        kwargs.get("structured_output_recovery", False))
    kwargs["defer_source_support_validation"] = defer_source_support_validation
    if concurrency_engine is None:
        return await _execute_structured_agent(**kwargs)
    from ..services.concurrency import call_slot
    profile = kwargs["profile"]
    attempts = kwargs.get("output_validation_max_attempts", OUTPUT_VALIDATION_MAX_ATTEMPTS)
    _validate_attempt_limit(attempts)
    # Queue waiting must not consume the model's response/repair deadline.
    deadline = min(profile.timeout_seconds, EDITOR_SECONDS) if kwargs.get("output_model") in {EvidenceEditorOutput, ResultEditorOutput} else profile.timeout_seconds * 2 * attempts + 5
    async with call_slot(concurrency_engine, profile, kwargs.get("egress_check"), timeout_seconds=deadline) as admission:
        result = await _execute_structured_agent(**kwargs)
    return replace(result, telemetry={**result.telemetry, "concurrency": admission})


async def _execute_structured_agent(
    *,
    profile: VLLMProfile,
    api_key: str | None,
    instructions: str,
    user_input: str,
    session_id: str,
    agent_name: str,
    egress_check: Callable[[], None] | None = None,
    output_validation_max_attempts: int = OUTPUT_VALIDATION_MAX_ATTEMPTS,
    output_model: type[BaseModel] = WAFAnalysisOutput,
    structured_output_recovery: bool = False,
    defer_source_support_validation: bool = False,
    conflict_repair_char_budget: int | None = None,
) -> AgentCallResult:
    _validate_source_support_defer(defer_source_support_validation, output_model, structured_output_recovery)
    _validate_attempt_limit(output_validation_max_attempts)
    _validate_decision_review_mode(output_model, output_validation_max_attempts, structured_output_recovery)
    if type(structured_output_recovery) is not bool:
        raise ValueError("invalid_structured_output_recovery_flag")
    if output_model not in {WAFAnalysisOutput, EvidenceCorrectionOutput, EvidenceSelectionOutput, EvidenceSelectionCorrectionOutput, EvidenceAssessmentOutput, SemanticAssessmentOutput, SecurityAnalysisOutput, SecurityAnalysisOutputV216, SecurityAnalysisOutputV238, EvidenceDecisionReviewOutput, EvidenceEditorOutput, ResultEditorOutput}:
        raise ValueError("unsupported_agent_output_contract")
    if issubclass(output_model, EvidenceCorrectionOutput) and output_validation_max_attempts != 1:
        raise ValueError("evidence_correction_requires_single_attempt")
    editor = output_model in {EvidenceEditorOutput, ResultEditorOutput}
    decision_review = output_model is EvidenceDecisionReviewOutput
    single_turn = editor or decision_review
    if editor and output_validation_max_attempts != 1:
        raise ValueError("evidence_editor_requires_single_attempt")
    timeout = min(profile.timeout_seconds, EDITOR_SECONDS) if editor else profile.timeout_seconds
    provider = provider_name(profile)
    base_url = profile.base_url
    if provider == "vllm":
        if egress_check is None:
            raise ValueError("vllm_egress_check_required")
        egress_check()
    if provider == "openai":
        if egress_check is not None:
            egress_check()
        from ..services.vllm_profiles import (
            normalize_and_validate_profile_url,
            validate_profile_provider_settings,
        )

        validate_profile_provider_settings(profile, has_api_key=bool(api_key))
        base_url = normalize_and_validate_profile_url(profile, "")
        if not isinstance(api_key, str) or not api_key or any(character.isspace() for character in api_key):
            raise ValueError("openai_api_key_required")
    # ModuAgent 0.6.2's public VLLMClient constructor does not document a TLS
    # verification override. Never silently weaken or ignore an HTTPS profile.
    if profile.base_url.startswith("https://") and not profile.tls_verify:
        raise ValueError("moduagent_https_requires_tls_verification")

    # Import lazily so stub mode and pure policy tests do not require ModuAgent.
    from moduagent import Agent, HttpxTransport, OpenAICompatibleClient, RetryConfig, RunLimits, VLLMClient
    from moduagent.output import PydanticOutputCodec

    async with AsyncExitStack() as stack:
        guarded_transport = None
        client_kwargs = {
            "base_url": base_url,
            "model": profile.model_name,
            "api_key": api_key,
            "timeout": timeout,
            "default_options": generation_options(profile, max_output_tokens=min(profile.max_output_tokens, EDITOR_TOKENS)) if editor else generation_options(profile),
        }
        client_type = VLLMClient
        if provider == "openai":
            http_client = await stack.enter_async_context(
                httpx.AsyncClient(verify=True, follow_redirects=False, trust_env=False)
            )
            guarded_transport = _OpenAICompletionTransport(HttpxTransport(client=http_client), egress_check)
            client_kwargs["transport"] = guarded_transport
            client_type = OpenAICompatibleClient
        else:
            http_client = await stack.enter_async_context(
                httpx.AsyncClient(verify=True, follow_redirects=False, trust_env=False)
            )
            guarded_transport = _VLLMEgressTransport(
                HttpxTransport(client=http_client), base_url, egress_check,
            )
            client_kwargs["transport"] = guarded_transport
        model = await stack.enter_async_context(client_type(**client_kwargs))
        attempts: list[dict[str, Any]] = []
        # Domain snippets have a separate encrypted-only channel. The safe
        # attempts below remain the sole source for retry instructions/metrics.
        output_validation_history: list[dict[str, Any]] = []
        previous_conflict_draft = None
        signature_base = None
        signature_retry_used = False
        result = None
        spec = None
        for attempt in range(1, output_validation_max_attempts + 1):
            repairing_output = attempt > 1
            run_user_input = user_input
            correction_envelope = None
            if (repairing_output and output_model is SecurityAnalysisOutputV238
                    and structured_output_recovery and previous_conflict_draft is not None
                    and attempts[-1]["provider_finish_reason"] == "stop"
                    and attempts[-1]["retry_kind"] == "schema_correction"):
                run_user_input, correction_envelope = correction_input(
                    user_input, previous_conflict_draft, previous_attempt=attempt - 1,
                    char_budget=conflict_repair_char_budget)
                if correction_envelope is not None:
                    # This channel is encrypted by the worker, never part of
                    # attempts/telemetry or the public analysis result.
                    output_validation_history[-1]["next_retry_context"] = {
                        "target_attempt": attempt, "envelope": correction_envelope}
            # A length/malformed/new complete result must not reuse old IDs.
            previous_conflict_draft = None
            run_instructions = instructions
            if signature_base is not None:
                signature_retry_used = True
                run_instructions += signature_instructions(signature_base, attempts[-1]["validation_issues"])
            elif repairing_output:
                run_instructions += "\n\n" + _retry_instructions(
                    attempts, profile.max_output_tokens, output_model,
                    structured_output_recovery=structured_output_recovery)
                if any(issue.get("type") == "signature_relation_changed" for issue in attempts[-1]["validation_issues"]):
                    run_instructions += "\n시그니처 비교 관계가 달라졌다. 원문으로 비교와 근거 및 판정을 함께 재검토한다."
            elif output_model in {SecurityAnalysisOutputV238, EvidenceDecisionReviewOutput}:
                run_instructions += (
                    f"\n\n응답 예산은 {profile.max_output_tokens} 출력 토큰이다. "
                    "이 안에서 완전한 JSON 객체를 끝까지 작성한다. "
                    "JSON 밖의 설명과 가독성만을 위한 들여쓰기는 생략한다.")
            output_codec = RecoveryCodec(
                PydanticOutputCodec(output_model), strict=provider == "openai", output_model=output_model,
                structured_output_recovery=structured_output_recovery,
                user_input=user_input if output_model in {SecurityAnalysisOutputV238, EvidenceDecisionReviewOutput} else None,
                defer_source_support_validation=defer_source_support_validation,
            )
            output_codec.signature_base = signature_base
            signature_base = None
            agent = Agent.create(
                name=f"{agent_name}-output-repair" if repairing_output else agent_name,
                model=model,
                instructions=run_instructions,
                output=output_codec,
                retry=RetryConfig(max_attempts=1 if single_turn else 2),
                limits=RunLimits(
                    max_model_turns=1 if single_turn else 2,
                    no_progress_model_turn_threshold=2,
                    timeout_seconds=timeout if single_turn else timeout * 2,
                ),
            )
            spec = agent.inspect()
            guarded_transport.reset()
            started = monotonic()
            result = await agent.run(
                run_user_input,
                session_id=session_id if not repairing_output else f"{session_id}:output-repair-{attempt - 1}",
            )
            attempts.append(
                _attempt_telemetry(
                    result,
                    attempt,
                    output_codec.validation_issues,
                    str(spec.agent_fingerprint) if spec.agent_fingerprint is not None else None,
                )
            )
            if guarded_transport is not None and guarded_transport.failure_code:
                attempts[-1]["error_code"] = guarded_transport.failure_code
            diagnostics = guarded_transport.response_diagnostics
            summary = _jsonable(result.error_summary)
            reason = diagnostics.get("provider_finish_reason")
            if reason is None and isinstance(summary, Mapping):
                candidate = summary.get("provider_finish_reason")
                reason = candidate if isinstance(candidate, str) and candidate in INCOMPLETE_FINISH_REASONS else None
            attempt_record = attempts[-1]
            if structured_output_recovery:
                attempt_record["json_normalizations"] = output_codec.json_normalizations
                if output_codec.signature_base is not None:
                    attempt_record["repair_scope"] = "signature_assessment"
                if output_codec.severity_correction and result.output is not None and reason == "stop":
                    attempt_record["severity_correction"] = output_codec.severity_correction
                if output_model is SecurityAnalysisOutputV238:
                    attempt_record["evidence_reference_normalizations"] = output_codec.evidence_reference_normalizations
                    attempt_record["deferred_source_support_issues"] = output_codec.deferred_source_support_issues
            attempt_record.update({
                "provider_finish_reason": reason,
                "duration_ms": round((monotonic() - started) * 1000),
                "max_output_tokens": min(profile.max_output_tokens, EDITOR_TOKENS) if editor else profile.max_output_tokens,
                "retry_kind": _retry_kind(attempt_record["error_code"], reason),
            })
            if structured_output_recovery and output_model is SecurityAnalysisOutputV238:
                attempt_record["conflict_correction_context"] = {
                    "version": CONFLICT_REPAIR_VERSION,
                    "included": correction_envelope is not None,
                }
            if attempt_record["usage"] is None:
                attempt_record["usage"] = diagnostics.get("usage")
            if attempt_record["error_code"] == OUTPUT_VALIDATION_FAILURE_CODE and reason == "stop":
                if output_codec.rejected_evidence_snapshot is not None:
                    output_validation_history.append({**output_codec.rejected_evidence_snapshot,
                        "attempt": attempt, "validation_issues": output_codec.validation_issues})
                    previous_conflict_draft = output_codec.conflict_draft
                if not signature_retry_used and attempt < output_validation_max_attempts:
                    signature_base = output_codec.signature_candidate
            if (
                result.output is not None
                or attempt_record["retry_kind"] is None
                or attempt == output_validation_max_attempts
            ):
                break

        if result is None or spec is None:  # pragma: no cover - defensive invariant
            raise RuntimeError("agent_execution_produced_no_result")
        output = result.output if isinstance(result.output, output_model) else None
        finish_reason = getattr(result.finish_reason, "value", result.finish_reason)
        error_summary = _jsonable(result.error_summary)
        safe_error = str(result.error) if result.error is not None else None
        if provider == "openai" or guarded_transport.failure_code or structured_output_recovery:
            error_code = attempts[-1]["error_code"]
            # HTTP/protocol diagnostics never persist provider response text.
            error_summary = {"code": error_code} if error_code else None
            safe_error = error_code if result.error is not None else None
        if error_summary and attempts[-1]["provider_finish_reason"]:
            error_summary = {**error_summary, "provider_finish_reason": attempts[-1]["provider_finish_reason"]}
        succeeded = str(finish_reason) == "completed" and output is not None
        telemetry = {
            "framework": "moduagent",
            "framework_version": framework_version(),
            "execution": "standard",
            "usage": attempts[-1]["usage"],
            "run_usage": _jsonable(result.run_usage),
            "metadata": _jsonable(result.metadata),
            "tool_trace": _jsonable(result.tool_trace),
            "error_summary": error_summary,
            "raw_provider_body_stored": False,
            "provider": provider,
            "thinking_enabled": None if provider == "openai" else False,
            "output_validation_retry": {
                "version": OUTPUT_RETRY_RECOVERY_VERSION if structured_output_recovery else OUTPUT_RETRY_VERSION,
                "attempted": len(attempts) > 1,
                "attempt_count": len(attempts),
                "max_attempts": output_validation_max_attempts,
                "recovered": len(attempts) > 1 and succeeded,
                "stop_reason": "completed" if succeeded else "attempt_limit" if attempts[-1]["retry_kind"] else "not_retryable",
                "max_transport_attempts_per_attempt": 1 if single_turn else 2,
                "attempts": attempts,
            },
        }
        if structured_output_recovery:
            telemetry["structured_output"] = {"version": STRUCTURED_JSON_VERSION,
                                               "bounded_wrapper_recovery": True}
            if output_model is SecurityAnalysisOutputV238:
                telemetry["structured_output"].update({"schema_preparation": SCHEMA_GUIDANCE_VERSION,
                                                       "compact_strict_wire_schema": True,
                                                       "reference_normalization_version": REFERENCE_NORMALIZATION_VERSION})
            elif decision_review:
                telemetry["structured_output"].update({"schema_preparation": SCHEMA_GUIDANCE_VERSION,
                                                       "compact_strict_wire_schema": True,
                                                       "decision_review_version": DECISION_REVIEW_VERSION})
        return AgentCallResult(
            output=output,
            grounding_history=output_validation_history,
            framework_run_id=str(result.run_id) if result.run_id is not None else None,
            agent_fingerprint=str(spec.agent_fingerprint) if spec.agent_fingerprint is not None else None,
            finish_reason=str(finish_reason),
            failure_id=str(result.failure_id) if result.failure_id is not None else None,
            error=safe_error,
            telemetry=telemetry,
        )
