"""Evaluate independent role outcomes under the v2.51 finalization policy."""
import asyncio
import hashlib
import json
import sys
from copy import deepcopy
from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from .agent.analyst_guidance import build_analyst_guidance
from .agent.execution_policy_v239 import (
    RULES_VERSION as JUDGMENT_RULES_VERSION,
    affected_normal_findings,
    apply_final_followup_policy,
    apply_integrity_guard,
    integrity_version_for_rules,
    verifier_policy_metadata,
    verifier_reasons,
)
from .agent.input_builder_v250 import (
    FIXED_RULES_VERSION as INPUT_RULES_VERSION, build_agent_input,
)
from .agent.input_builder_v249 import decode_request, request_integrity
from .agent.legacy_prompts_v251 import FIXED_RULES_VERSION
from .agent.legacy_prompts_v239 import SEMANTIC_RULES_VERSIONS, V3_RULES_VERSIONS
from .agent.policy import VerifierPolicyContext
from .agent.verdict_policy_v251 import POLICY_VERSION, resolve_verdict
from .agent.security_analysis_v234 import conflict_observed as effective_conflict_observed
from .models import AgentRun, Analysis, ModelProfileStatus, VLLMProfile, VLLMTestRun
from .services.crypto import CryptoService
from .services.input_schemas import pin_schema, schema_metadata
from .services.internal_egress import allowed_targets_from_db
from .services.parser_versions import apply_parser_snapshot, parser_metadata, read_parser_snapshot
from .services.payload_decoding import DECODER_VERSION
from .services.prompt_snapshots import pin_analysis_prompt
from .services.test_execution_statistics import PARSER_WARNING_CODES, VERIFIER_REASON_CODES, fixed_codes
from .services.vllm_profiles import (
    TargetNotAllowedError, normalize_and_validate_profile_url, profile_fingerprint, validate_profile_provider_settings,
)
from .worker import (
    WorkerExecutionError, measured_run, measured_step, encrypted_json, step_output,
    _event_document as _original_event_document, _decode_payload_step, _public_parser_metadata,
)
from .agent.grounded_agent_v246 import _execute_grounded_agent, _run_role_tasks
from .worker_v239 import RoleProfile, _agent_step_output, _inference_event, _organize_evidence, _parallel_eligible


def process_moduagent(
    db: Session,
    crypto: CryptoService,
    analysis: Analysis,
    allowed_targets: str,
    verifier_confidence_threshold: float,
    *, request_check=None,
) -> None:
    # Legacy positional argument is retained for callers, never used as policy.
    with measured_run(db, analysis) as run:
        _process_moduagent_steps(db, crypto, analysis, run, allowed_targets, verifier_confidence_threshold, request_check=request_check)


def _process_moduagent_steps(
    db: Session,
    crypto: CryptoService,
    analysis: Analysis,
    run: AgentRun,
    allowed_targets: str,
    verifier_confidence_threshold: float,
    *, request_check=None,
) -> None:
    with measured_step(db, crypto, run, 1, "input", "이벤트 입력 검증") as step:
        from .services.analysis_retries import (check_profile, execution_request_check, load_execution_snapshot,
                                               make_execution_snapshot)
        from .services.agent_configuration import (profile_metadata as role_metadata, select_verifier,
                                                  role_request_check, validate_role_profile)
        from .agent.grounding_repair import REPAIR_RESERVED_TOKENS, decision_diagnostics
        # Check retries BEFORE either legacy pin function could reconstruct a
        # missing snapshot using a current/default policy or field definition.
        pinned_execution = load_execution_snapshot(analysis, crypto) if (analysis.retry_of_analysis_id or
            (analysis.execution_snapshot_ciphertext and not analysis.model_test_run_id)) else None
        # History only: definitions never enter system/user messages. An old
        # unversioned queued event uses the original default, not today's rules.
        schema_snapshot = pin_schema(db, crypto, analysis, selection_origin="legacy_default")
        inference_event, signature_context_metadata = _inference_event(analysis, crypto)
        parser_snapshot = read_parser_snapshot(crypto, analysis)
        step_output(crypto, step, {"input_schema": schema_snapshot}, {
            "input_schema": schema_metadata(schema_snapshot),
        })
        from .services.test_runs import analysis_test_run, named_test_request_check, selected_test_request_check
        named_run = analysis_test_run(db, analysis)
        if named_run is not None:
            if named_run.execution_mode != "moduagent" or analysis.analysis_purpose != "test":
                raise WorkerExecutionError("test_run_execution_mode_mismatch")
            if named_run.configuration_hash or named_run.configuration_snapshot_json is not None:
                from .services.candidate_configurations import verify_configuration
                verify_configuration(named_run, crypto, analysis)
            check_named = named_test_request_check(db.get_bind(), named_run.id)
            check_named()
            previous_check = request_check
            def combined_check():
                if previous_check:
                    previous_check()
                check_named()
            request_check = combined_check
            verifier_confidence_threshold = named_run.profile_metadata["verifier_confidence_threshold"]
        prompt = pin_analysis_prompt(db, crypto, analysis, origin="legacy_execution")
        if prompt.fixed_rules_version != FIXED_RULES_VERSION:
            raise WorkerExecutionError("unsupported_candidate_execution")
        # Retry and lease recovery reuse pinned roles. Candidate qualification
        # retains its dedicated claim checks and always evaluates its own model.
        if pinned_execution is not None:
            profile = check_profile(db, pinned_execution)
            verifier_confidence_threshold = pinned_execution.verifier_confidence_threshold
            snapshot_check = execution_request_check(db.get_bind(), pinned_execution)
            before_snapshot_check = request_check
            def check_snapshot():
                if before_snapshot_check:
                    before_snapshot_check()
                snapshot_check()
            request_check = check_snapshot
        elif analysis.model_test_run_id:
            test_run = db.get(VLLMTestRun, analysis.model_test_run_id)
            claim = db.info.get("model_validation_claim")
            if analysis.analysis_purpose != "test" or test_run is None or not test_run.include_dataset or not claim or claim[0] != analysis.model_test_run_id:
                raise WorkerExecutionError("model_validation_claim_required")
            profile = db.get(VLLMProfile, test_run.profile_id)
            if profile is None or profile.status == "disabled" or profile_fingerprint(profile) != test_run.profile_fingerprint:
                raise WorkerExecutionError("model_validation_profile_changed")
        elif named_run is not None:
            profile = db.get(VLLMProfile, named_run.profile_id)
        elif analysis.analysis_purpose == "test":
            from .services.vllm_profiles import assignment_block_reason
            profile = db.scalar(select(VLLMProfile).where(VLLMProfile.is_test.is_(True)))
            if profile is not None and assignment_block_reason(db, profile):
                raise WorkerExecutionError("test_model_profile_not_verified")
            if profile is not None:
                check_selected = selected_test_request_check(db.get_bind(), profile.id, profile_fingerprint(profile))
                prior_test_check = request_check
                def check_legacy_test():
                    if prior_test_check:
                        prior_test_check()
                    check_selected()
                request_check = check_legacy_test
        else:
            profile = db.scalar(
                select(VLLMProfile).where(VLLMProfile.status == ModelProfileStatus.production.value)
            )
        if profile is None:
            raise WorkerExecutionError("test_model_profile_required" if analysis.analysis_purpose == "test" else "production_model_profile_required")
        if pinned_execution is not None:
            verifier_profile = check_profile(db, pinned_execution, role="verifier")
        elif analysis.model_test_run_id:
            verifier_profile = profile
        elif named_run is not None:
            saved = named_run.profile_metadata.get("verifier_profile")
            # Older named runs were explicitly single-profile; never apply a
            # new Verifier assignment retroactively to their queued items.
            verifier_profile = validate_role_profile(db, db.get(VLLMProfile, saved["model_profile_id"]),
                saved["profile_fingerprint"]) if saved else profile
        else:
            verifier_profile = select_verifier(db, analysis.analysis_purpose, profile)
        # Recheck the egress boundary in the worker, including profiles that
        # were changed outside the administrator API. No event is sent yet.
        try:
            normalized_url = normalize_and_validate_profile_url(profile, allowed_targets_from_db(db) if profile.provider == "vllm" else "")
            api_key = crypto.decrypt_text(profile.api_key_ciphertext) if profile.api_key_ciphertext else None
            validate_profile_provider_settings(profile, has_api_key=bool(api_key and api_key.strip()))
        except TargetNotAllowedError as exc:
            raise WorkerExecutionError(str(exc)) from None
        if normalized_url != profile.base_url:
            raise WorkerExecutionError("production_model_profile_url_not_normalized")
        provider = profile.provider
        egress_check = role_request_check(db.get_bind(), profile, request_check, require_verified=False,
                                          internal_only=analysis.internal_only)
        verifier_check = role_request_check(db.get_bind(), verifier_profile, request_check,
            require_verified=verifier_profile.id != profile.id and not analysis.model_test_run_id,
            internal_only=analysis.internal_only)
        verifier_key = crypto.decrypt_text(verifier_profile.api_key_ciphertext) if verifier_profile.api_key_ciphertext else None
        verifier_metadata = role_metadata(verifier_profile)
        profile_metadata = {
            "llm_provider": provider,
            "model_profile": profile.name,
            "model_profile_id": profile.id,
            "model_name": profile.model_name,
            "profile_fingerprint": profile_fingerprint(profile),
            "external_data_approved": profile.external_data_approved,
        }
        # Capture the selected profile even when a later model call fails.
        analysis.model_profile = profile.name
        from .services.evidence_editor import EditorSnapshot, capture_editor
        if pinned_execution is not None:
            editor_snapshot = pinned_execution.evidence_editor
        elif analysis.model_test_run_id:
            editor_snapshot = None  # Candidate qualification uses no other model.
        elif named_run is not None:
            editor_snapshot = EditorSnapshot.model_validate_json(crypto.decrypt_text(
                named_run.evidence_editor_snapshot_ciphertext)) if named_run.evidence_editor_snapshot_ciphertext else None
        else:
            editor_snapshot = capture_editor(db, analysis.analysis_purpose, profile)
        if pinned_execution is None:
            execution = make_execution_snapshot(analysis, profile, prompt, verifier_confidence_threshold, verifier_profile, editor_snapshot, crypto=crypto)
            analysis.execution_snapshot_ciphertext = crypto.encrypt_text(execution.model_dump_json())
            # Persist before parsing/context/Primary failures can lose provenance.
            # The measured-step commit also persists this; the early commit is
            # deliberate so failures inside this same input step remain pinned.
            db.commit()
        raw_payload = crypto.decrypt_text(analysis.payload_ciphertext)
        fingerprint_parts = (prompt.instructions_hash, prompt.evidence_pipeline["sha256"],
                             profile_fingerprint(profile), profile_fingerprint(verifier_profile),
                             analysis.source_system, analysis.event_id, raw_payload)
        input_fingerprint = hashlib.sha256(":".join(fingerprint_parts).encode("utf-8")).hexdigest()
        run.fingerprint = input_fingerprint
        step.input_ciphertext = encrypted_json(crypto, {**_original_event_document(analysis), "payload": raw_payload})
        step_output(crypto, step, {"valid": True, "payload_chars": len(raw_payload), "input_schema": schema_snapshot}, {
            "input_fingerprint": input_fingerprint,
            "prompt": prompt.metadata(),
            "verifier_confidence_threshold": verifier_confidence_threshold,
            **profile_metadata,
            "verifier_profile": verifier_metadata,
            "parser": parser_metadata(parser_snapshot),
        })

    integrity = None
    with measured_step(
        db, crypto, run, 2, "parser", "범용 HTTP 파싱", {"payload": raw_payload}
    ) as step:
        parsed = apply_parser_snapshot(raw_payload, parser_snapshot, waf_vendor=analysis.waf_vendor)
        offset = parsed.get("request_partition", {}).get("metadata_span", [0, 0])[1]
        integrity = request_integrity(raw_payload, parsed, offset,
            version=integrity_version_for_rules(JUDGMENT_RULES_VERSION))
        step_output(crypto, step, {**parsed, **({"request_integrity": integrity} if integrity is not None else {})}, {
            "parser_version": parser_snapshot["engine_version"],
            "parser": parser_metadata(parser_snapshot),
            "parse_status": parsed["parse_status"],
            "parser_warning_codes": fixed_codes(parsed.get("warnings"), PARSER_WARNING_CODES),
            "fallback_llm_used": False,
            **({"request_integrity": {"version": integrity["version"], "status": integrity["status"],
                "issue_codes": [item["code"] for item in integrity["issues"]],
                "limitation_codes": integrity["limitations"]}} if integrity is not None else {}),
        })

    if offset:
        with measured_step(db, crypto, run, 3, "decoder", "인코딩 문자열 해석",
                           {"payload": raw_payload, "request_start": offset}) as step:
            decoding = decode_request(raw_payload, offset)
            step_output(crypto, step, decoding, {
                "decoder_version": DECODER_VERSION, "execution": "deterministic_local_preprocessor",
                "item_count": len(decoding["items"]), "scan_truncated": decoding["scan_truncated"],
                "llm_called": False,
            })
    else:
        decoding = _decode_payload_step(db, crypto, run, raw_payload)
    with measured_step(db, crypto, run, 4, "agent_input", "분석 입력 구성") as step:
        try:
            agent_input = build_agent_input(
                inference_event, raw_payload, parsed,
                min(profile.context_window - profile.max_output_tokens,
                    verifier_profile.context_window - verifier_profile.max_output_tokens), 0,
                decoding=decoding,
                prompt_reserved_tokens=prompt.reserved_tokens + REPAIR_RESERVED_TOKENS,
                evidence_selection=prompt.fixed_rules_version == FIXED_RULES_VERSION,
                request_integrity=integrity,
                fixed_rules_version=INPUT_RULES_VERSION,
            )
        except ValueError as exc:
            if exc.args == ("agent_context_budget_too_small",):
                raise WorkerExecutionError("agent_context_budget_too_small") from None
            raise
        analysis.input_truncated = agent_input.input_truncated
        submitted_event = json.loads(agent_input.text)["event"]
        signature_context_metadata = {**signature_context_metadata,
            "submitted": "signature_explanation" in submitted_event,
            "submitted_complete": ("signature_explanation" in inference_event
                and submitted_event.get("signature_explanation") == inference_event["signature_explanation"])}
        pipeline_history = ({"evidence_pipeline": prompt.evidence_pipeline}
                            if prompt.evidence_pipeline is not None else {})
        pipeline_metadata = ({"evidence_pipeline_version": prompt.evidence_pipeline["version"],
                              "evidence_pipeline_hash": prompt.evidence_pipeline["sha256"]}
                             if prompt.evidence_pipeline is not None else {})
        step_output(crypto, step, {"user_input": agent_input.text,
                                   "retained_payload_spans": agent_input.retained_payload_spans,
                                   "body_evidence_layout": agent_input.body_evidence_layout,
                                   **pipeline_history}, {
            "input_schema": schema_metadata(schema_snapshot),
            "decoder_version": DECODER_VERSION,
            "input_truncated": agent_input.input_truncated,
            "submitted_payload_chars": agent_input.submitted_payload_chars,
            "prompt_reserved_tokens": prompt.reserved_tokens,
            "evidence_repair_reserved_tokens": REPAIR_RESERVED_TOKENS,
            "shared_role_input": True,
            "signature_explanation": signature_context_metadata,
            "evidence_source_scope": "submitted_raw_spans",
            **pipeline_metadata,
        })

    from .agent.analyst_assessment import build_analyst_assessment
    assessment_enabled = prompt.fixed_rules_version == FIXED_RULES_VERSION
    semantic_enabled = JUDGMENT_RULES_VERSION in SEMANTIC_RULES_VERSIONS
    security_analysis_enabled = JUDGMENT_RULES_VERSION in V3_RULES_VERSIONS
    parallel = _parallel_eligible(db.get_bind(), agent_input.input_truncated, profile, verifier_profile)
    call_common = dict(
        # Grounding uses the explicit detached inference event and resolver,
        # never an ORM object shared between role tasks.
        analysis=None, raw_payload=raw_payload, input_truncated=agent_input.input_truncated,
        submitted_payload_spans=agent_input.retained_payload_spans,
        assessment_enabled=assessment_enabled, semantic_enabled=semantic_enabled,
        security_analysis_enabled=security_analysis_enabled,
        fixed_rules_version=JUDGMENT_RULES_VERSION, user_input=agent_input.text,
        concurrency_engine=db.get_bind(),
        decision_review_char_budget=agent_input.estimated_input_token_budget * 3,
    )
    def call_arguments(role):
        is_primary = role == "primary"
        return {**call_common, "parsed": deepcopy(parsed), "inference_event": deepcopy(inference_event),
            "profile": RoleProfile.capture(profile if is_primary else verifier_profile),
            "api_key": api_key if is_primary else verifier_key,
            "instructions": prompt.primary_instructions if is_primary else prompt.verifier_instructions,
            "session_id": f"{analysis.id}:{role}", "agent_name": f"waf-{role}",
            "egress_check": egress_check if is_primary else verifier_check}

    active_steps = {}
    def start_role(role):
        is_primary = role == "primary"
        context = measured_step(db, crypto, run, 5 if is_primary else 7,
            "llm_primary" if is_primary else "llm_verifier",
            "Primary LLM 판정" if is_primary else "독립 Verifier LLM 판정",
            {"system_instructions": prompt.primary_instructions if is_primary else prompt.verifier_instructions,
             "user_input": agent_input.text})
        active_steps[role] = (context, context.__enter__())

    def finish_role(role, call):
        context, step = active_steps[role]
        if role == "primary":
            run.framework_run_id = call.framework_run_id
            run.fingerprint = call.agent_fingerprint or input_fingerprint
            # A faster failed Verifier may already have recorded its failure.
            # A successful Primary must not erase it when completing later.
            run.failure_id = call.failure_id or run.failure_id
        elif call.failure_id:
            run.failure_id = call.failure_id
        step_output(crypto, step, _agent_step_output(call), {
            **call.telemetry, **(profile_metadata if role == "primary" else verifier_metadata),
            "role_schedule": "parallel_known_required" if parallel else "sequential",
            "independent_of_primary": role == "verifier",
            "input_truncated": agent_input.input_truncated,
            "original_payload_chars": agent_input.original_payload_chars,
            "submitted_payload_chars": agent_input.submitted_payload_chars,
            "estimated_input_token_budget": agent_input.estimated_input_token_budget,
        })
        step.status = "completed" if call.succeeded else "failed"
        active_steps.pop(role)
        context.__exit__(None, None, None)

    verifier = None
    try:
        start_role("primary")
        calls = {"primary": call_arguments("primary")}
        if parallel:
            start_role("verifier")
            calls["verifier"] = call_arguments("verifier")
        completed_calls = asyncio.run(_run_role_tasks(calls, finish_role))
        primary = completed_calls["primary"]
        verifier = completed_calls.get("verifier")
    finally:
        exception = sys.exc_info()
        for role, (context, step) in list(active_steps.items()):
            step.status = "failed"
            step.metadata_json = {**step.metadata_json, "error_code": "role_execution_interrupted"}
            context.__exit__(*exception)
    if not primary.succeeded:
        raise WorkerExecutionError("primary_agent_failed")

    with measured_step(db, crypto, run, 6, "policy", "독립 검증 필요성 판정") as step:
        policy_context = VerifierPolicyContext(
            waf_action=analysis.waf_action,
            parser_status=str(parsed.get("parse_status") or "failed"),
            input_truncated=agent_input.input_truncated,
            confidence_threshold=verifier_confidence_threshold,
            evidence_grounding_failed=bool(primary.telemetry.get("evidence_grounding", {}).get("rejected_count")),
            interpretation_conflict=effective_conflict_observed(primary) if security_analysis_enabled else None,
            fixed_rules_version=JUDGMENT_RULES_VERSION,
        )
        reasons = verifier_reasons(primary.output, policy_context)
        if parallel and not reasons:
            raise WorkerExecutionError("preverified_policy_mismatch")
        if affected_normal_findings(primary.output, agent_input.request_integrity, raw_payload, parsed):
            reasons.append("input_integrity_requires_review")
        step.input_ciphertext = encrypted_json(crypto, {
            "primary_verdict": primary.output.verdict.value,
            "primary_confidence": primary.output.confidence_score,
            "waf_action": analysis.waf_action,
            "parser_status": policy_context.parser_status,
            "input_truncated": policy_context.input_truncated,
        })
        step_output(crypto, step, {"execute_verifier": bool(reasons), "reasons": reasons}, {
            "confidence_threshold": verifier_confidence_threshold,
            "execute_verifier": bool(reasons),
            "verifier_reason_codes": fixed_codes(reasons, VERIFIER_REASON_CODES),
            "verifier_started_early": parallel,
        })

    if reasons and not parallel:
        with measured_step(
            db, crypto, run, 7, "llm_verifier", "독립 Verifier LLM 판정",
            {"system_instructions": prompt.verifier_instructions, "user_input": agent_input.text},
        ) as step:
            verifier = _execute_grounded_agent(**call_arguments("verifier"))
            step_output(crypto, step, _agent_step_output(verifier), {
                **verifier.telemetry, **verifier_metadata, "independent_of_primary": True,
                "role_schedule": "sequential",
            })
            step.status = "completed" if verifier.succeeded else "failed"
            if verifier.failure_id:
                run.failure_id = verifier.failure_id

    final_sequence = 8 if reasons else 7
    with measured_step(
        db, crypto, run, final_sequence, "finalize", "최종 판정 결합 및 저장",
        {
            "primary": primary.output.model_dump(mode="json"),
            "verifier": verifier.output.model_dump(mode="json") if verifier and verifier.output else None,
            "policy_reasons": reasons,
        },
    ) as step:
        from .agent.security_analysis_v234 import canonical_evidence
        evidence, issues, omitted = canonical_evidence(primary, verifier)
        resolution = resolve_verdict(primary, verifier, reasons, verifier_confidence_threshold,
                                     evidence, issues, omitted)
        finalization = resolution.finalization
        integrity_metadata = None
        if agent_input.request_integrity is not None:
            output, integrity_metadata = apply_integrity_guard(
                finalization.output, agent_input.request_integrity, raw_payload, parsed)
            finalization = replace(finalization, output=output)
            if integrity_metadata["downgraded_to_inconclusive"]:
                resolution = replace(resolution, finalization=finalization,
                                     reason="input_integrity_limited", adopted_role=None)
        final_output, followup_metadata = apply_final_followup_policy(
            finalization.output, analysis.waf_action, JUDGMENT_RULES_VERSION)
        finalization = replace(finalization, output=final_output)
        diagnostics = decision_diagnostics(primary, verifier, finalization, parsed, agent_input.input_truncated)
        if followup_metadata is not None:
            diagnostics["followup_policy"] = followup_metadata
        if integrity_metadata is not None:
            diagnostics["request_integrity"] = integrity_metadata
            if integrity_metadata["issue_codes"]:
                diagnostics["input_signals"].append("input_integrity_observed")
            if integrity_metadata["downgraded_to_inconclusive"]:
                diagnostics["inconclusive_reasons"].append("input_integrity_limited")
        result = final_output.model_dump(mode="json")
        if assessment_enabled and not security_analysis_enabled:
            result["analyst_assessment"] = build_analyst_assessment(primary, verifier)
        result.update({
            "diagnostics": diagnostics,
            "schema_version": "waf-analysis-v2",
            "analyst_guidance": build_analyst_guidance(
                final_output, incomplete_execution=bool(reasons and (verifier is None or not verifier.succeeded)),
                evidence_rejected=any(bool(call and call.telemetry.get("evidence_grounding", {}).get("rejected_count")) for call in (primary, verifier)),
            ),
            "primary": primary.output.model_dump(mode="json"),
            "verifier": {
                "executed": finalization.verifier_executed,
                "agreement": finalization.agreement,
                "reasons": list(finalization.verifier_reasons),
                "failure_id": verifier.failure_id if verifier else None,
                "error": verifier.error if verifier else finalization.verifier_failure,
                "output": verifier.output.model_dump(mode="json") if verifier and verifier.output else None,
                "framework_run_id": verifier.framework_run_id if verifier else None,
            },
            "policy": {
                **prompt.metadata(),
                "verifier_confidence_threshold": verifier_confidence_threshold,
                "disagreement_or_failure_becomes_inconclusive": False,
            },
            "agent": {
                "role_profiles": {"primary": profile_metadata, "verifier": verifier_metadata},
                "framework": "moduagent",
                "input_schema": schema_metadata(schema_snapshot),
                "parser": _public_parser_metadata(parser_snapshot),
                "framework_version": primary.telemetry.get("framework_version"),
                "execution": "standard",
                "tools": [],
                "preprocessors": [DECODER_VERSION] + ([integrity["version"]] if integrity is not None else []),
                "llm_provider": provider,
                "model_name": profile.model_name,
                "model_profile_id": profile.id,
                "profile_fingerprint": profile_metadata["profile_fingerprint"],
                "external_data_approved": profile.external_data_approved,
                "thinking_enabled": False if provider == "vllm" else None,
            },
        })
        if security_analysis_enabled:
            from .agent.security_analysis_v234 import (conflict_observed, decision_evidence_ids,
                guidance, observational_summary, role_result)
            from .result_contracts import validate_new_result
            summary = (final_output.summary_ko if resolution.adopted_role else
                       observational_summary(primary, verifier, finalization, integrity_metadata))
            for retired in ("recommended_checks", "analyst_checks", "tuning_recommendation", "conflicting_evidence"):
                result.pop(retired, None)
            result.update(schema_version="waf-analysis-v3", evidence=evidence, decision_issues=issues,
                omitted_issue_count=omitted, interpretation_conflict=conflict_observed(primary) or conflict_observed(verifier),
                summary_ko=summary, analyst_guidance=guidance(summary, final_output, primary, verifier, finalization),
                primary=role_result(primary, "primary", evidence, issues))
            result["verifier"]["output"] = role_result(verifier, "verifier", evidence, issues)
            if resolution.adopted_role:
                selected = result["primary"] if resolution.adopted_role == "primary" else result["verifier"]["output"]
                decision_ids = selected["evidence_ids"]
                if not verifier.succeeded:
                    result["analyst_guidance"]["limitations"] = [
                        "추가 검증을 완료하지 못해 원문과 대조한 1차 분석 결과를 사용했습니다."
                    ]
            else:
                decision_ids = decision_evidence_ids(final_output, evidence)
            result["policy"].update(decision_evidence_ids=decision_ids,
                **verifier_policy_metadata(JUDGMENT_RULES_VERSION))
            result["policy"]["verifier_policy_version"] = POLICY_VERSION
            result = validate_new_result(result)
        encrypted_result = result
        relation_metadata = {}
        if prompt.fixed_rules_version == FIXED_RULES_VERSION:
            from .agent.evidence_relations_v238 import build_evidence_relations, EvidenceRelationsError
            try:
                links = build_evidence_relations(primary, verifier, evidence=result["evidence"])
            except EvidenceRelationsError:
                raise WorkerExecutionError("evidence_relations_invalid") from None
            # Internal, encrypted administrator view only. Never extend the
            # closed public result or turn an evidence link into a verdict.
            encrypted_result = {**result, "evidence_relations": links}
            relation_metadata = {"evidence_relations_version": links["version"],
                                 "evidence_relation_group_count": len(links["groups"])}
        step_output(crypto, step, encrypted_result, {
            "agreement": finalization.agreement, "verifier_executed": finalization.verifier_executed,
            "verdict_resolution": resolution.trace(),
            **relation_metadata,
        })
        analysis.verdict = final_output.verdict.value
        analysis.severity = final_output.threat_analysis.severity.value
        analysis.threat_category = final_output.threat_analysis.category
        analysis.confidence_score = final_output.confidence_score
        analysis.summary_ko = result["summary_ko"]
        analysis.result_json = result
        analysis.prompt_version = prompt.prompt_version
        analysis.model_profile = profile.name

    if editor_snapshot is not None:
        _organize_evidence(db, crypto, analysis, run, final_sequence + 1, editor_snapshot, request_check)
