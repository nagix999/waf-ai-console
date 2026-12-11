"""Ground 500-character catalog selections with the v2.39 judgment policy."""

import asyncio
import json
from copy import deepcopy
from dataclasses import replace

from pydantic import Field

from .contracts import AgentVerdict, EvidenceCorrectionOutput, EvidenceItem, ThreatSeverity, WAFAnalysisOutput
from .evidence import EvidenceSourceResolver
from .executor import AgentCallResult
from .executor_v238 import execute_structured_agent
from .source_catalog_v245 import MAX_EXCERPT_CHARS
from ..models import Analysis
from ..worker import (WorkerExecutionError, _dedupe_checks, _event_document as _original_event_document,
                      _failed_agent_call, _invalid_relation_representatives)


class ResolvedEvidence(EvidenceItem):
    excerpt: str = Field(min_length=1, max_length=MAX_EXCERPT_CHARS)


class ResolvedAnalysisOutput(WAFAnalysisOutput):
    evidence: list[ResolvedEvidence] = Field(default_factory=list, max_length=5)


def resolve_selection(output, catalog, sources):
    evidence, resolutions, issues = [], [], []
    items = catalog.get("items", [])
    by_id = {item["source_id"]: item for item in items}
    for index, selection in enumerate(output.evidence):
        item = by_id.get(selection.source_id)
        reason = None
        if item is None or len(by_id) != len(items):
            reason = "candidate_not_found"
        else:
            field, excerpt = item["field"], item["excerpt"]
            start, end = item["start"], item["end"]
            if field == "payload" or field.startswith("payload."):
                if (type(start) is not int or type(end) is not int
                        or not 0 <= start < end <= len(sources.raw_payload)
                        or sources.raw_payload[start:end] != excerpt
                        or sources.submitted_spans is None
                        or not any(a <= start < end <= b for a, b in sources.submitted_spans)
                        or (field != "payload" and not any(a <= start < end <= b for a, b in sources._payload_ranges(field[8:])))):
                    reason = "candidate_source_invalid"
            reason = reason or sources.rejection_reason(field, excerpt)
        if reason:
            issues.append({"index": index, "reason": reason})
            continue
        evidence.append(ResolvedEvidence(field=field, excerpt=excerpt, interpretation_ko=selection.interpretation_ko))
        resolutions.append({"index": index, "source_id": selection.source_id, "field": field,
                            "start": start, "end": end})
    # Unresolved selections are retained in encrypted raw output, never turned
    # into fabricated excerpts. The worker MUST downgrade if any stay unresolved.
    values = {name: getattr(output, name) for name in ResolvedAnalysisOutput.model_fields}
    return ResolvedAnalysisOutput.model_construct(**{**values, "evidence": evidence}), issues, resolutions


def _ground_output_evidence(
    output: ResolvedAnalysisOutput,
    analysis: Analysis,
    raw_payload: str,
    parsed: dict | None = None,
    *, sources: EvidenceSourceResolver | None = None, force_inconclusive: bool = False,
) -> tuple[ResolvedAnalysisOutput, dict[str, object]]:
    sources = sources or EvidenceSourceResolver(raw_payload, _event_document(analysis), parsed)
    grounded = [item for item in output.evidence if sources.matches(item.field, item.excerpt)]
    rejected_count = len(output.evidence) - len(grounded)
    downgraded = output.verdict != AgentVerdict.inconclusive and (not grounded or force_inconclusive)
    semantic = output.signature_assessment.version == "signature-assessment-v2"

    if downgraded or force_inconclusive:
        validated = output.model_copy(
            update={
                "verdict": AgentVerdict.inconclusive,
                "confidence_score": min(output.confidence_score, 0.49),
                "summary_ko": (
                    "인용 교정만으로 기존 판정을 뒷받침하기 어려워 보류합니다. 남은 원문 근거와 요청 맥락을 확인하세요."
                    if force_inconclusive else
                    "LLM이 제시한 판정 근거를 지정된 입력 필드의 원문에서 확인할 수 없어 최종 판정을 보류합니다."
                ),
                "threat_analysis": output.threat_analysis.model_copy(
                    update={"severity": ThreatSeverity.UNKNOWN}
                ),
                "evidence": grounded,
                "recommended_checks": [] if semantic else _dedupe_checks(
                    output.recommended_checks,
                    "원본 HTTP 요청과 이벤트 필드에서 판정 근거를 다시 확인하세요.",
                ),
                "tuning_recommendation": output.tuning_recommendation.model_copy(
                    update={
                        "recommended": False,
                        "scope": None,
                        "proposal_ko": None,
                        "risk_ko": "원문 근거 검증 실패 상태에서는 튜닝을 제안하지 않습니다.",
                        "validation_ko": None,
                    }
                ),
            }
        )
    elif rejected_count:
        validated = output.model_copy(
            update={
                "evidence": grounded,
                "recommended_checks": [] if semantic else _dedupe_checks(
                    output.recommended_checks,
                    "일부 LLM 근거가 지정된 필드의 원문과 일치하지 않아 제외되었습니다. 남은 근거를 직접 확인하세요.",
                ),
            }
        )
    else:
        validated = output

    validated = ResolvedAnalysisOutput.model_validate(validated.model_dump(mode="json"))
    return validated, {
        "mode": "field_exact_substring",
        "checked_count": len(output.evidence),
        "accepted_count": len(grounded),
        "rejected_count": rejected_count,
        "downgraded_to_inconclusive": downgraded,
        "correction_requires_review": force_inconclusive,
        "raw_values_stored": False,
    }


def _ground_agent_call(
    call: AgentCallResult,
    analysis: Analysis,
    raw_payload: str,
    parsed: dict | None = None,
    *, sources: EvidenceSourceResolver | None = None, force_inconclusive: bool = False,
) -> AgentCallResult:
    if call.output is None:
        return call
    output, grounding = _ground_output_evidence(
        call.output, analysis, raw_payload, parsed, sources=sources, force_inconclusive=force_inconclusive,
    )
    return replace(
        call,
        output=output,
        telemetry={**call.telemetry, "evidence_grounding": grounding},
    )


async def _run_role_tasks(calls, finished):
    """Only this coordinator persists analysis steps using its own Session.

    Role calls never receive that Session. Admission and permission checks
    retain their separate short-lived Sessions and shared server slots.

    Completion is recorded as each role finishes, not when the slower role
    finishes. A failed Primary cancels any remaining Verifier work. Cancellation
    releases local slots but does not promise remote GPU cancellation.
    """
    tasks = {asyncio.create_task(_execute_grounded_agent_async(**kwargs)): role
             for role, kwargs in calls.items()}
    pending = set(tasks)
    results = {}
    try:
        while pending:
            done, pending = await asyncio.wait(pending, return_when=asyncio.FIRST_COMPLETED)
            for task in sorted(done, key=lambda item: tasks[item] != "primary"):
                role = tasks[task]
                results[role] = task.result()
                finished(role, results[role])
            if "primary" in results and not results["primary"].succeeded:
                return results
        return results
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def _execute_grounded_agent(**kwargs):
    return asyncio.run(_execute_grounded_agent_async(**kwargs))


async def _execute_grounded_agent_async(*, analysis, raw_payload, parsed, input_truncated,
                            submitted_payload_spans=None, assessment_enabled=False, semantic_enabled=False,
                            security_analysis_enabled=False, inference_event=None, fixed_rules_version="waf-system-v2.39",
                            decision_review_char_budget=None, **kwargs):
    from .contracts import (EvidenceSelectionOutput, EvidenceSelectionCorrectionOutput, EvidenceAssessmentOutput,
                                 SemanticAssessmentOutput, SecurityAnalysisOutput, SecurityAnalysisOutputV216,
                                 SecurityAnalysisOutputV220)
    from .contracts_v238 import SecurityAnalysisOutputV238, EvidenceDecisionReviewOutput, has_directional_content
    from .evidence_decision_review_v238 import (
        VERSION as REVIEW_VERSION, MAX_LOGICAL_ATTEMPTS, REVIEW_INSTRUCTIONS,
        NEUTRAL_THREAT, logical_attempts_used, review_base, review_input, hold_summary,
    )
    from .source_repair_recovery_v239 import VERSION as SOURCE_RECOVERY_VERSION, eligibility_reason
    from .evidence_candidates import (
        REPAIR_INSTRUCTIONS as SELECTION_REPAIR_INSTRUCTIONS,
        apply_selection_corrections,
    )
    from .grounding_repair import (
        REPAIR_INSTRUCTIONS, REPAIR_VERSION, apply_corrections, correction_input,
        evidence_issues, failure_category, has_content_evidence, resolve_evidence,
    )
    document = json.loads(kwargs["user_input"])
    catalog = document.get("evidence_candidates")
    if fixed_rules_version != "waf-system-v2.39":
        raise WorkerExecutionError("unsupported_candidate_execution")
    selection_version = "evidence-selection-v5"
    selecting = isinstance(catalog, dict) and catalog.get("version") == selection_version
    if not security_analysis_enabled:
        raise WorkerExecutionError("unsupported_security_output_contract")
    if not selecting:
        # Never bypass the pinned exclusion policy via legacy field/excerpt
        # output when a new execution's catalog is missing or mismatched.
        raise WorkerExecutionError("evidence_selection_catalog_invalid")
    linked = True
    security_model = (SecurityAnalysisOutputV238 if linked else SecurityAnalysisOutput
                      if fixed_rules_version == "waf-system-v2.15" else SecurityAnalysisOutputV216)
    selection_model = (security_model if security_analysis_enabled else SemanticAssessmentOutput if semantic_enabled
                       else EvidenceAssessmentOutput if assessment_enabled else EvidenceSelectionOutput)
    repair_instructions = SELECTION_REPAIR_INSTRUCTIONS if selecting else REPAIR_INSTRUCTIONS
    if selecting:
        kwargs["output_model"] = selection_model
    kwargs["structured_output_recovery"] = True
    # Only this grounded path can defer source-role errors; no unchecked
    # intermediate result can bypass the source validation and repair below.
    kwargs["defer_source_support_validation"] = security_model is SecurityAnalysisOutputV238
    # Use existing headroom only. Never remove original input or grow the
    # selected profile's allowance to fit an unvalidated prior explanation.
    kwargs["conflict_repair_char_budget"] = decision_review_char_budget
    repair_instructions += ("\nsignature_support_not_allowed는 시그니처 또는 등록 설명을 공격/정상 근거로 인용한 오류다. "
        "source_support_not_allowed는 후보의 allowed_supports와 분류가 맞지 않는 오류다. "
        "후보의 field와 allowed_supports를 대조하고 기존 supports가 허용된 실제 요청 출처만 고른다. "
        "같은 해석과 분류를 실제 요청 원문으로 뒷받침할 수 있을 때만 출처를 교정한다. "
        "시그니처나 등록 설명만으로 작성한 해석이면 requires_reanalysis=true로 표시하고 해당 index는 생략한다.")
    if submitted_payload_spans is None:
        submitted_payload_spans = ((0, len(raw_payload)),) if document["event"].get("payload") == raw_payload else ()
    sources = EvidenceSourceResolver(
        raw_payload, inference_event if inference_event is not None else _original_event_document(analysis), parsed,
        submitted_payload_spans=submitted_payload_spans, submitted_event=document["event"],
        decoding_hints=document.get("decoded_payload_hints"),
    )
    history, attempts = [], []
    original_kwargs = dict(kwargs)
    original_output, requested_indexes = None, set()
    original_selection = None
    requires_review, resolution_count = False, 0
    skipped_reason, context_only = None, False
    interpretation_conflict = False
    original_relations = []
    original_interpretations = None
    initial_call = None
    for attempt in range(2):
        try:
            call = await execute_structured_agent(**kwargs)
        except Exception as exc:
            call = _failed_agent_call(exc)
        expected_model = ((EvidenceSelectionCorrectionOutput if attempt else selection_model) if selecting
                          else (EvidenceCorrectionOutput if attempt else WAFAnalysisOutput))
        if call.succeeded and type(call.output) is not expected_model:
            call = replace(call, output=None, finish_reason="error", error="unexpected_agent_output_contract",
                           telemetry={**call.telemetry, "error_summary": {"code": "output_validation_failed"}})
        raw_output = call.output
        issues, resolutions = [], []
        if call.succeeded:
            if selecting:
                if not attempt:
                    original_interpretations = raw_output
                    expanded = raw_output.to_selection(input_truncated=input_truncated)
                    original_selection = expanded.legacy_bridge()
                    if linked:
                        original_relations = [item.model_dump(mode="json") for item in expanded.evidence_relations]
                    interpretation_conflict = bool(security_analysis_enabled and raw_output.interpretation_conflict)
                    selection = original_selection
                else:
                    selection, patch_issues = apply_selection_corrections(original_selection, raw_output, requested_indexes)
                    issues.extend(patch_issues)
                    requires_review = raw_output.requires_reanalysis or bool(patch_issues)
                merged, selection_issues, resolutions = resolve_selection(selection, catalog, sources)
                issues.extend(selection_issues)
                from .evidence_source_policy_v239 import source_support_issues
                # The source-role restriction is pinned for this revision;
                # a model cannot turn a registered explanation into request evidence.
                policy_issues = source_support_issues(selection, catalog,
                    fixed_rules_version="waf-system-v2.39")
                issues.extend(policy_issues)
                if policy_issues:
                    rejected = {item["index"] for item in policy_issues}
                    kept = [(source, item) for source, item in zip(resolutions, merged.evidence, strict=True)
                            if source["index"] not in rejected]
                    resolutions = [source for source, _ in kept]
                    merged = merged.model_copy(update={"evidence": [item for _, item in kept]})
                merged = merged.model_copy(update={"input_truncated": input_truncated})
            elif not attempt:
                original_output, resolutions = resolve_evidence(raw_output, sources)
                merged = original_output.model_copy(update={"input_truncated": input_truncated})
            else:
                merged, patch_issues, resolutions = apply_corrections(original_output, raw_output, requested_indexes, sources)
                issues.extend(patch_issues)
                requires_review = raw_output.requires_reanalysis or bool(patch_issues)
                merged = merged.model_copy(update={"input_truncated": input_truncated})
            issues.extend(evidence_issues(merged, sources))
            context_only = False
            if attempt and issues:
                requires_review = True
            if (attempt or selecting) and merged.verdict != AgentVerdict.inconclusive and not has_content_evidence(merged, sources):
                requires_review, context_only = True, True
            if not has_directional_content(merged, selection, resolutions):
                # Source correction may remove the only matching direction.
                # Never keep that decisive verdict or flip it to its opposite.
                requires_review, context_only = True, True
            call = replace(call, output=merged)
        resolution_count += len(resolutions)
        # Arbitrary field paths/excerpts occur only inside the encrypted history.
        history.append({"attempt": attempt + 1,
                        "output_validation_history": call.grounding_history,
                        "output": raw_output.model_dump(mode="json") if raw_output else None,
                        **({"expanded_output": expanded.model_dump(mode="json")} if not attempt and call.succeeded else {}),
                        "resolved_output": call.output.model_dump(mode="json") if call.output else None,
                        "source_resolutions": resolutions,
                        "rejected_evidence": issues,
                        **({"assessment": {**selection.model_dump(mode="json", include={"evidence", "decision_issue"}),
                            **({"interpretation_conflict": interpretation_conflict} if security_analysis_enabled else {}),
                            **({"evidence_relations": original_relations} if linked else {})}}
                           if selecting and assessment_enabled and call.succeeded else {}),
                        **({"correction_user_input": kwargs["user_input"],
                            "correction_instructions": repair_instructions} if attempt else {})})
        attempts.append({"attempt": attempt + 1, "framework_run_id": call.framework_run_id,
                         "finish_reason": call.finish_reason, "issues": issues,
                         "usage": call.telemetry.get("usage"),
                         "concurrency": call.telemetry.get("concurrency"),
                         "output_validation_retry": call.telemetry.get("output_validation_retry")})
        if not attempt and call.succeeded:
            initial_call = call
        if attempt or not call.succeeded or not issues:
            break
        corrected_input = correction_input(original_kwargs["user_input"], original_selection if selecting else original_output, issues)
        requested_indexes = {item["index"] for item in json.loads(corrected_input)["evidence_correction"]["items"]}
        if not requested_indexes:
            requires_review, skipped_reason = True, "feedback_budget_exceeded"
            break
        kwargs = {**original_kwargs,
                  # A citation-only task has its own versioned instructions;
                  # the pinned judgment policy/output contract is not rewritten.
                  "instructions": repair_instructions,
                  "user_input": corrected_input,
                  "agent_name": original_kwargs["agent_name"] + "-evidence-repair",
                  "session_id": original_kwargs["session_id"] + ":evidence-repair",
                  # No nested schema-repair loop on this one extra model call.
                  "output_validation_max_attempts": 1,
                  "defer_source_support_validation": False,
                  "output_model": EvidenceSelectionCorrectionOutput if selecting else EvidenceCorrectionOutput}
    source_recovery = {"version": SOURCE_RECOVERY_VERSION, "eligible": False,
                       "attempted": False, "recovered": False, "excluded_count": 0,
                       "skipped_reason": None}
    failed_source_call = None
    # A failed correction has no accepted output/resolutions. Its empty final
    # loop variables cannot serve as a review basis. Keep that failure intact
    # and use a detached copy of the first, fully decoded analysis instead.
    basis_history = history[-1]
    if not call.succeeded and len(attempts) == 2:
        reason = eligibility_reason(initial_call, call, initial_output=original_interpretations,
            initial_selection=original_selection, initial_record=history[0], attempts=attempts,
            requested_indexes=requested_indexes)
        source_recovery["skipped_reason"] = reason
        if reason is None:
            source_recovery["eligible"] = True
            failed_source_call = call
            basis_history = deepcopy(history[0])
            selection = original_selection
            issues = deepcopy(basis_history["rejected_evidence"])
            resolutions = deepcopy(basis_history["source_resolutions"])
            call = initial_call
            requires_review, context_only = True, False
    relation_rejected = 0
    ambiguous_relations = False
    excluded_indexes = {issue["index"] for issue in issues
                        if type(issue.get("index")) is int and 0 <= issue["index"] < len(selection.evidence)} if call.succeeded else set()
    if call.succeeded and len(attempts) == 2 and failed_source_call is None and raw_output.requires_reanalysis:
        # A source-only correction cannot certify the meaning of any of its
        # requested claims when the model explicitly asks for reinterpretation.
        excluded_indexes.update(requested_indexes)
    if call.succeeded and linked and original_relations:
        from .evidence_relations_v238 import assert_relation_sources, EvidenceRelationsError
        invalid_representatives = _invalid_relation_representatives(
            original_relations, selection, resolutions, call.output)
        invalid_representatives.update(excluded_indexes)
        for _ in range(5):
            invalid_representatives.update(relation["representative_index"] for relation in original_relations
                if any(index in invalid_representatives for index in relation["related_indexes"]))
        try:
            assert_relation_sources(selection.model_dump(mode="json"), resolutions, relations=original_relations)
        except EvidenceRelationsError as exc:
            # Missing dependencies are already localized above. A separate
            # valid group must not be discarded because another group lost
            # its source. Ambiguous mappings/conflicts still fail closed.
            if exc.code != "evidence_relation_source_missing" or not invalid_representatives:
                invalid_representatives.update(item["representative_index"] for item in original_relations)
                ambiguous_relations = True
            requires_review = True
        if invalid_representatives:
            excluded_indexes.update(invalid_representatives)
            # Keep the exact model/history output for audit, but never expose
            # an integrated claim whose essential source did not survive.
            basis_history["excluded_relation_indexes"] = sorted(invalid_representatives)
            accepted = [item for source, item in zip(resolutions, call.output.evidence, strict=True)
                        if source["index"] not in invalid_representatives]
            relation_rejected = len(call.output.evidence) - len(accepted)
            call = replace(call, output=call.output.model_copy(update={"evidence": accepted}))
            requires_review = True
    if call.succeeded and excluded_indexes:
        # Also remove standalone claims marked for reinterpretation; they need
        # not have declared a relation to be ineligible for final presentation.
        basis_history["excluded_relation_indexes"] = sorted(excluded_indexes)
        accepted = {tuple(getattr(item, key) for key in ("field", "excerpt", "interpretation_ko"))
                    for item in call.output.evidence}
        resolved_items = [ResolvedEvidence.model_validate(item) for item in basis_history["resolved_output"]["evidence"]]
        kept = [(source, item) for source, item in zip(basis_history["source_resolutions"], resolved_items, strict=True)
                if source["index"] not in excluded_indexes
                and (item.field, item.excerpt, item.interpretation_ko) in accepted]
        call = replace(call, output=call.output.model_copy(update={"evidence": [item for _, item in kept]}))
    citation_recovered = len(attempts) == 2 and call.succeeded and not issues and not requires_review
    review_metadata = {"version": REVIEW_VERSION, "attempted": False, "recovered": False,
                       "skipped_reason": None, "excluded_count": len(excluded_indexes)}
    if call.succeeded and requires_review:
        # Exclusion is deterministic and applies even when no model budget
        # remains. A skipped review must not preserve an alias of a rejected
        # claim or an interpretation depending on that alias.
        base, context_error = None, None
        try:
            base, blocked = review_base(original_interpretations, selection,
                basis_history["source_resolutions"], catalog, excluded_indexes)
            excluded_indexes.update(blocked)
            basis_history["excluded_relation_indexes"] = sorted(excluded_indexes)
            safe_items = [item for source, item in zip(basis_history["source_resolutions"],
                [ResolvedEvidence.model_validate(item) for item in basis_history["resolved_output"]["evidence"]], strict=True)
                if source["index"] not in excluded_indexes]
            call = replace(call, output=call.output.model_copy(update={"evidence": safe_items}))
        except (TypeError, ValueError, KeyError):
            context_error = "review_context_invalid"
        used = logical_attempts_used(attempts)
        reason = None
        if len(attempts) != 2:
            reason = "source_repair_not_completed"
        elif used is None:
            reason = "attempt_budget_unknown"
        elif used >= MAX_LOGICAL_ATTEMPTS:
            reason = "attempt_budget_exhausted"
        elif any(issue.get("reason") == "correction_index_not_requested" for issue in issues):
            reason = "ambiguous_correction"
        elif ambiguous_relations:
            reason = "ambiguous_relations"
        if reason is None:
            reason = context_error
            if base is None and reason is None:
                reason = "no_independent_request_evidence"
        review_text = (review_input(base, catalog, document, decision_review_char_budget)
                       if reason is None and base is not None else None)
        if reason is None and review_text is None:
            reason = "review_input_budget_unavailable"
        review_metadata.update(skipped_reason=reason, excluded_count=len(excluded_indexes))
        if reason is None:
            review_metadata["attempted"] = True
            review_kwargs = {**original_kwargs, "instructions": original_kwargs["instructions"] + "\n\n" + REVIEW_INSTRUCTIONS,
                "user_input": review_text, "output_model": EvidenceDecisionReviewOutput,
                "defer_source_support_validation": False, "output_validation_max_attempts": 1,
                "agent_name": original_kwargs["agent_name"] + "-decision-review",
                "session_id": original_kwargs["session_id"] + ":decision-review"}
            try:
                review_call = await execute_structured_agent(**review_kwargs)
            except Exception as exc:
                review_call = _failed_agent_call(exc)
            review_metadata["recovered"] = False
            before = basis_history
            record = {**before, "attempt": 3, "kind": "decision_review",
                "output_validation_history": review_call.grounding_history,
                "output": review_call.output.model_dump(mode="json") if review_call.output else None,
                "correction_user_input": review_text, "correction_instructions": review_kwargs["instructions"]}
            if failed_source_call is not None:
                # Do not present the original decision as a validated outcome
                # of a review which has not yet passed its full source checks.
                for key in ("expanded_output", "resolved_output", "assessment", "source_resolutions"):
                    record.pop(key, None)
                record["recovery_basis_attempt"] = 1
            if review_call.succeeded and type(review_call.output) is EvidenceDecisionReviewOutput:
                try:
                    reviewed = review_call.output.to_analysis()
                    review_expanded = reviewed.to_selection(input_truncated=input_truncated)
                    review_selection = review_expanded.legacy_bridge()
                    review_merged, review_issues, review_resolutions = resolve_selection(review_selection, catalog, sources)
                    review_issues.extend(source_support_issues(review_selection, catalog, fixed_rules_version="waf-system-v2.39"))
                    review_issues.extend(evidence_issues(review_merged, sources))
                    if review_issues or not has_directional_content(review_merged, review_selection, review_resolutions):
                        raise ValueError("decision_review_grounding_invalid")
                    review_relations = [item.model_dump(mode="json") for item in review_expanded.evidence_relations]
                    from .evidence_relations_v238 import assert_relation_sources
                    assert_relation_sources(review_selection.model_dump(mode="json"), review_resolutions, relations=review_relations)
                    call = replace(review_call, output=review_merged.model_copy(update={"input_truncated": input_truncated}))
                    selection, resolutions, original_relations = review_selection, review_resolutions, review_relations
                    interpretation_conflict = reviewed.interpretation_conflict
                    requires_review, context_only = False, False
                    resolution_count += len(resolutions)
                    review_metadata["recovered"] = True
                    record.update(expanded_output=review_expanded.model_dump(mode="json"),
                        resolved_output=call.output.model_dump(mode="json"), source_resolutions=resolutions,
                        rejected_evidence=[], excluded_relation_indexes=[],
                        assessment={**selection.model_dump(mode="json", include={"evidence", "decision_issue"}),
                            "interpretation_conflict": interpretation_conflict, "evidence_relations": original_relations})
                except (TypeError, ValueError, KeyError):
                    review_metadata["skipped_reason"] = "review_grounding_invalid"
            if not review_metadata["recovered"]:
                review_metadata["skipped_reason"] = review_metadata["skipped_reason"] or "review_failed"
            record["decision_review_validated"] = review_metadata["recovered"]
            history.append(record)
            attempts.append({"attempt": 3, "kind": "decision_review", "framework_run_id": review_call.framework_run_id,
                "finish_reason": review_call.finish_reason, "issues": [], "usage": review_call.telemetry.get("usage"),
                "concurrency": review_call.telemetry.get("concurrency"),
                "output_validation_retry": review_call.telemetry.get("output_validation_retry")})
    if failed_source_call is not None:
        source_recovery.update(attempted=review_metadata["attempted"], recovered=review_metadata["recovered"],
            excluded_count=len(excluded_indexes), skipped_reason=review_metadata["skipped_reason"])
        if not review_metadata["recovered"]:
            # No failed->completed hold shortcut: retain the original failure
            # for retry eligibility and model/official-evaluation qualification.
            call = failed_source_call
    if call.succeeded:
        call = _ground_agent_call(call, analysis, raw_payload, parsed, sources=sources, force_inconclusive=requires_review)
        if security_analysis_enabled and (requires_review or call.telemetry["evidence_grounding"].get("downgraded_to_inconclusive")):
            call = replace(call, output=call.output.model_copy(update={"summary_ko":
                hold_summary(history, context_only=context_only,
                    review_failed=review_metadata["attempted"] and not review_metadata["recovered"]),
                "threat_analysis": call.output.threat_analysis.model_copy(update=NEUTRAL_THREAT)}))
        if selecting:
            grounding = {**call.telemetry["evidence_grounding"], "mode": "selected_raw_source",
                         "checked_count": len(original_selection.evidence), "rejected_count": len(issues)}
            call = replace(call, telemetry={**call.telemetry, "evidence_grounding": grounding})
    retry = {"version": selection_version if selecting else REPAIR_VERSION,
             "mode": "source_selection" if selecting else "citations_only",
             "attempted": len(attempts) > 1, "attempt_count": len(attempts), "max_attempts": 3 if review_metadata["attempted"] else 2,
             "recovered": citation_recovered, "decision_review_attempted": review_metadata["attempted"],
             "requires_review": requires_review, "resolved_source_count": resolution_count,
             "context_only_evidence": context_only,
             "skipped_reason": skipped_reason,
             "attempts": attempts}
    if call.output:
        history[-1]["validation_outcome"] = {"verdict": call.output.verdict.value,
            "requires_review": requires_review, "decision_review_recovered": review_metadata["recovered"]}
    return replace(call, grounding_history=history,
                   telemetry={**call.telemetry, "evidence_grounding_retry": retry,
                              "evidence_decision_review": review_metadata,
                              "evidence_source_recovery": source_recovery,
                              **({"evidence_relation_rejected_count": relation_rejected} if linked else {}),
                              "failure_category": failure_category(call)})
