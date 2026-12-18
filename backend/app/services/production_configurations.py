"""One transactional Production mutation path, qualified by frozen evidence."""
from sqlalchemy import select

from ..time_display import as_kst
from ..agent import (
    legacy_prompts_v240, legacy_prompts_v241, legacy_prompts_v242,
    legacy_prompts_v243, legacy_prompts_v244, legacy_prompts_v245, legacy_prompts_v246, legacy_prompts_v247, legacy_prompts_v248, legacy_prompts_v249, legacy_prompts_v250, legacy_prompts_v251,
)
from ..models import (AccessAudit, AgentConfiguration, Analysis, EvidenceEmbeddingProfile, ProductionPromotion,
                      PromptPolicyState, PromptPolicyVersion, InputSchemaVersion, TestEvaluation, TestRun, VLLMProfile, ValidationDatasetItem,
                      ValidationDatasetVersion, ParserJob)
from .agent_configuration import configuration_document, profile_metadata, validate_role_profile, has_input_budget
from .analysis import AnalysisIngestError
from .candidate_configurations import (capture_candidate_embedding, configuration_digest, select_display_for_purpose,
                                       snapshot_from_run, verify_configuration)
from .embedding_profiles import resolve_embedding_profile
from .change_events import record_change
from .evidence_editor import ApprovedEditorImplementationMismatch, capture_editor_profile
from .input_schemas import (activate_schema_version, get_schema_state, get_schema_version,
                            load_definition, pin_schema)
from .official_evaluations import METRICS_VERSION, ground_truth_metadata
from .prompt_policies import get_active_policy, get_policy_version, read_policy_text
from .prompt_snapshots import SIGNATURE_SNAPSHOT_RULES, approved_production_record, pin_analysis_prompt
from .test_runs import describe_run, write_lock
from .vllm_profiles import profile_fingerprint
from .parser_versions import (BASELINE_ID, VENDOR_RULE_ENGINES, activate_parser_version, ensure_parser_state,
                              legacy_parser_snapshot, parser_metadata, pin_parser)
from .signature_explanations import (ensure_state as explanation_state, pin_snapshot as pin_explanations,
                                     activate_version as activate_explanations)


# Recheck a versioned candidate with the same engine that produced its official evaluation.
QUALIFIED_CANDIDATE_RULES = {
    rules.FIXED_RULES_VERSION: rules for rules in (legacy_prompts_v240, legacy_prompts_v241, legacy_prompts_v242,
                                                  legacy_prompts_v243, legacy_prompts_v244, legacy_prompts_v245, legacy_prompts_v246, legacy_prompts_v247, legacy_prompts_v248, legacy_prompts_v249, legacy_prompts_v250, legacy_prompts_v251)
}


def fail(code):
    raise AnalysisIngestError(code, 409)


def live_snapshot(db, crypto, settings, *, roles=None, prompt_id=None, schema_id=None,
                  parser_id=None, include_parser=None, signature_explanation_id=None, candidate_rules=None):
    snapshot, _ = _live_snapshot(db, crypto, settings, roles=roles, prompt_id=prompt_id, schema_id=schema_id,
        parser_id=parser_id, include_parser=include_parser, signature_explanation_id=signature_explanation_id,
        candidate_rules=candidate_rules)
    return snapshot


def _live_snapshot(db, crypto, settings, *, roles=None, prompt_id=None, schema_id=None,
                   parser_id=None, include_parser=None, signature_explanation_id=None, candidate_rules=None,
                   allow_unavailable_editor=False):
    production = roles is None and prompt_id is None
    roles = roles or configuration_document(db)["assignments"]["production"]
    primary = db.get(VLLMProfile, roles["primary_profile_id"]) if roles["primary_profile_id"] else None
    verifier = db.get(VLLMProfile, roles["verifier_profile_id"] or primary.id) if primary else None
    editor_id = roles["evidence_editor_profile_id"] or (primary.id if primary else None)
    editor_profile = db.get(VLLMProfile, editor_id) if roles["evidence_editor_enabled"] and editor_id else None
    temporary = TestRun(profile_id=primary.id if primary else None,
        profile_fingerprint=profile_fingerprint(primary) if primary else None,
        profile_metadata={"verifier_profile": profile_metadata(verifier) if verifier else {
            "model_profile_id": None, "profile_fingerprint": None},
            "verifier_confidence_threshold": settings.verifier_confidence_threshold})
    queued_prompt = pin_analysis_prompt(db, crypto, temporary, version_id=prompt_id, production=production,
                                        candidate_rules=candidate_rules)
    selected_explanations = explanation_state(db).active_version_id if production else signature_explanation_id
    if queued_prompt.fixed_rules_version in SIGNATURE_SNAPSHOT_RULES:
        pin_explanations(db, crypto, temporary, version_id=selected_explanations,
                         selection_origin="production" if production else "candidate")
    elif selected_explanations is not None:
        raise ValueError("signature_explanation_requires_current_instructions")
    pin_schema(db, crypto, temporary, version=get_schema_version(db, schema_id) if schema_id else None)
    state = ensure_parser_state(db)
    pin_parser(db, crypto, temporary, version_id=parser_id or state.active_version_id,
               selection_origin="production" if production else "candidate")
    if include_parser is None:
        latest = db.scalar(select(ProductionPromotion).order_by(
            ProductionPromotion.created_at.desc(), ProductionPromotion.id.desc()).limit(1))
        # Preserve historical five-component promotion hashes while the
        # original parser remains active. An untracked parser change must
        # instead be visible as drift, never hidden by the legacy shape.
        include_parser = not (latest and latest.snapshot_json.get("schema_version") == 1
                              and state.active_version_id == BASELINE_ID)
    from .evidence_display_jobs_v4 import DisplayEditorSnapshot, capture_display_profile
    from .evidence_embedding_display_jobs import EmbeddingDisplaySnapshot

    record = approved_production_record(db) if production else None
    approved_editor = record.snapshot_json.get("evidence_editor", {}) if record else {}
    warning = None
    if production and approved_editor.get("method") == "embedding":
        editor = select_display_for_purpose(db, crypto, "production") if roles["evidence_editor_enabled"] else None
    elif not production and roles.get("evidence_embedding_profile_id") is not None:
        editor = capture_candidate_embedding(db, crypto, roles["evidence_embedding_profile_id"],
                                            roles.get("evidence_embedding_threshold"),
                                            version=roles.get("evidence_embedding_version"))
    elif editor_profile and not production:
        editor = capture_display_profile(editor_profile)
    else:
        try:
            editor = capture_editor_profile(editor_profile, db=db) if editor_profile else None
        except ApprovedEditorImplementationMismatch as exc:
            if not allow_unavailable_editor:
                raise
            editor = None
            warning = exc.warning
    if isinstance(editor, (DisplayEditorSnapshot, EmbeddingDisplaySnapshot)):
        temporary.display_editor_snapshot_ciphertext = crypto.encrypt_text(editor.model_dump_json())
    else:
        temporary.evidence_editor_snapshot_ciphertext = crypto.encrypt_text(editor.model_dump_json()) if editor else None
    snapshot = snapshot_from_run(temporary, crypto, include_parser=include_parser)
    if warning:
        # Historical metadata for display and comparison only. No runnable
        # editor snapshot was constructed or persisted on this path.
        snapshot["evidence_editor"] = approved_editor
    return snapshot, warning


def ensure_baseline(db, crypto, settings):
    write_lock(db)
    if db.scalar(select(ProductionPromotion.id).limit(1)):
        return
    snapshot = live_snapshot(db, crypto, settings)
    row = ProductionPromotion(kind="baseline", configuration_hash=configuration_digest(snapshot),
        snapshot_json=snapshot, actor_id="system:canonical-v5")
    db.add(row)
    db.flush()
    record_change(db, category="configuration", actor=row.actor_id, action="capture_production_baseline",
        resource_type="production_configuration", resource_id=row.id, after=snapshot)


def current_configuration(db, crypto, settings, *, allow_unavailable_editor=False):
    snapshot, warning = _live_snapshot(db, crypto, settings, allow_unavailable_editor=allow_unavailable_editor)
    latest = db.scalar(select(ProductionPromotion).where(ProductionPromotion.kind == "promotion")
        .order_by(ProductionPromotion.created_at.desc(), ProductionPromotion.id.desc()).limit(1))
    digest = configuration_digest(snapshot)
    profile_names = {p.id: p.name for p in db.scalars(select(VLLMProfile))}
    profile_names.update({p.id: p.name for p in db.scalars(select(EvidenceEmbeddingProfile))})
    if snapshot["evidence_editor"].get("method") == "embedding":
        selected = select_display_for_purpose(db, crypto, "production")
        profile_names[selected.profile_id] = selected.profile_name
    version_names = {p.id: f"v{p.version_number} · {p.name}" for cls in (PromptPolicyVersion, InputSchemaVersion) for p in db.scalars(select(cls))}
    from ..models import SignatureExplanationVersion
    version_names.update({p.id: f"v{p.version_no} — {p.name}" for p in db.scalars(select(SignatureExplanationVersion))})
    return {"configuration_id": latest.id if latest else None, "configuration_hash": digest,
        "snapshot": snapshot, "profile_names": profile_names, "version_names": version_names,
        "source_test_run_id": latest.source_test_run_id if latest else None,
        "applied_at": as_kst(latest.created_at) if latest else None,
        "drifted": bool(warning or (latest and latest.configuration_hash != digest)),
        **({"configuration_warning": warning} if warning else {})}


def official_document(record):
    if not record:
        return None
    return {"id": record.id, "test_run_id": record.test_run_id, "created_at": as_kst(record.created_at),
        "configuration_hash": record.configuration_hash, "summary": record.summary_json,
        "metrics_version": record.metrics_version}


def official_for_hash(db, digest):
    return db.scalar(select(TestEvaluation).join(TestRun, TestRun.id == TestEvaluation.test_run_id)
        .join(ValidationDatasetVersion, ValidationDatasetVersion.id == TestRun.dataset_version_id)
        .where(ValidationDatasetVersion.is_published.is_(True), TestEvaluation.configuration_hash == digest,
        TestEvaluation.evaluation_kind == "ground_truth", TestEvaluation.metrics_version == METRICS_VERSION,
        TestRun.stopped_at.is_(None))
        .order_by(TestEvaluation.created_at.desc(), TestEvaluation.revision.desc()).limit(1))


def schema_diff(db, crypto, current_id, candidate_id):
    def fields(identifier):
        return {f.name: f.model_dump(mode="json") for f in load_definition(get_schema_version(db, identifier), crypto)}
    before, after = fields(current_id), fields(candidate_id)
    diff = [{"field": key, "before": before.get(key), "after": after.get(key)}
            for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key)]
    return {"schema_changed": current_id != candidate_id, "field_diff": diff,
        "compatibility_warnings": ["input_contract_changed_review_required"] if diff else []}


def preflight(db, crypto, settings, identifier):
    run = db.get(TestRun, identifier, populate_existing=True)
    if not run:
        raise AnalysisIngestError("test_run_not_found", 404)
    current = current_configuration(db, crypto, settings, allow_unavailable_editor=True)
    checks = []
    def check(code, passed):
        remedies = {"tested_profiles_still_valid": "open_llm_profile", "tested_instructions_still_current": "open_instructions",
                    "parser_structure_reviewed": "open_parsers"}
        remediation = None
        if not passed and code != "current_production_configuration_consistent":
            remediation = {"kind": remedies.get(code, "rerun_test"), "resource_id": None if code in remedies else run.id}
        checks.append({"code": code, "passed": bool(passed), "remediation": remediation})
    if current.get("configuration_warning"):
        # This is the comparison baseline for replacing the unavailable editor.
        # A second drift would make the approval an unsafe baseline for review.
        approved = approved_production_record(db)
        check("current_production_configuration_consistent", current["configuration_hash"] == approved.configuration_hash)
    try:
        snapshot = verify_configuration(run, crypto)
    except (ValueError, AnalysisIngestError):
        snapshot = None
    check("candidate_snapshot_valid", snapshot is not None)
    summary = describe_run(db, run, detail=False, reference_basis="initial")
    check("candidate_completed_without_failures", summary.status == "completed" and summary.failed == 0
          and summary.rejected == 0 and summary.completed > 0 and not run.accepting_items and run.stopped_at is None)
    check("official_approved_evaluation", run.test_purpose == "official_evaluation"
          and run.evaluation_mode == "ground_truth" and not run.official_evaluation_pending)
    evaluation = db.scalar(select(TestEvaluation).where(TestEvaluation.test_run_id == run.id,
        TestEvaluation.evaluation_kind == "ground_truth").order_by(TestEvaluation.revision.desc()).limit(1))
    version = db.get(ValidationDatasetVersion, run.dataset_version_id) if run.dataset_version_id else None
    approved_ids = run.approved_item_version_ids or []
    approved = list(db.scalars(select(ValidationDatasetItem).where(ValidationDatasetItem.id.in_(approved_ids))))
    from .validation_datasets import digest
    check("published_membership_valid", version and version.is_published and approved_ids and len(approved) == len(approved_ids)
        and sorted(approved_ids) == sorted(version.item_version_ids)
        and version.membership_hash == digest(sorted(version.item_version_ids))
        and all(item.reference_verdict is not None for item in approved))
    frozen = evaluation.summary_json if evaluation else None
    check("official_snapshot_matches_candidate", evaluation and frozen and
        evaluation.configuration_hash == run.configuration_hash and evaluation.metrics_version == METRICS_VERSION
        and frozen.get("status") == "completed" and frozen.get("failed") == 0
        and frozen.get("completed") == len(approved_ids)
        and frozen.get("evaluation_summary", {}).get("evaluable") == len(approved_ids)
        and frozen.get("ground_truth") == ground_truth_metadata(db, run))
    valid_profiles = True
    same_instructions = False
    grouping_supported = snapshot is not None
    if snapshot:
        selected_editor = snapshot["evidence_editor"]
        embedding = selected_editor.get("method") == "embedding"
        if selected_editor["enabled"] and not embedding:
            from .candidate_configurations import require_legacy_editor_admission
            try:
                require_legacy_editor_admission()
            except AnalysisIngestError:
                grouping_supported = False
        try:
            for role in ("primary", "verifier", "evidence_editor"):
                selected = snapshot[role]
                if role == "evidence_editor" and not selected["enabled"]:
                    continue
                if role == "evidence_editor" and embedding:
                    resolve_embedding_profile(db, crypto, selected["profile_id"],
                                              expected_fingerprint=selected["profile_fingerprint"])
                    continue
                profile = validate_role_profile(db, db.get(VLLMProfile, selected["profile_id"]), selected["profile_fingerprint"])
                if profile.api_key_ciphertext:
                    key = crypto.decrypt_text(profile.api_key_ciphertext)
                    if not key or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in key):
                        raise ValueError("model_profile_api_key_unavailable")
                if role != "evidence_editor" and not has_input_budget(profile, read_policy_text(get_policy_version(db, snapshot["prompt"]["policy_version_id"]), crypto)):
                    raise ValueError("agent_context_budget_too_small")
            parser = snapshot.get("parser")
            candidate_now = live_snapshot(db, crypto, settings, roles={
                "primary_profile_id": snapshot["primary"]["profile_id"],
                "verifier_profile_id": snapshot["verifier"]["profile_id"],
                "evidence_editor_enabled": selected_editor["enabled"] and not embedding,
                "evidence_editor_profile_id": None if embedding else selected_editor["profile_id"],
                "evidence_embedding_profile_id": selected_editor["profile_id"] if embedding else None,
                "evidence_embedding_version": selected_editor["version"] if embedding else None,
                "evidence_embedding_threshold": selected_editor["threshold"] if embedding else None},
                prompt_id=snapshot["prompt"]["policy_version_id"], schema_id=snapshot["input_schema"]["version_id"],
                parser_id=parser["version_id"] if parser else BASELINE_ID,
                signature_explanation_id=snapshot.get("signature_explanations", {}).get("version_id"),
                include_parser=snapshot["schema_version"] >= 2,
                candidate_rules=QUALIFIED_CANDIDATE_RULES.get(snapshot["prompt"]["fixed_rules_version"]))
            same_instructions = candidate_now == snapshot
        except ValueError:
            valid_profiles = False
    else:
        valid_profiles = False
    check("candidate_evidence_grouping_supported", grouping_supported)
    check("tested_profiles_still_valid", valid_profiles)
    check("tested_instructions_still_current", same_instructions)
    if run.display_editor_snapshot_ciphertext:
        from .evidence_embedding_display_jobs_v2 import qualification
        try:
            ready_display = qualification(db, run, crypto)["ready"]
        except (ValueError, TypeError):
            ready_display = False
        check("display_editor_completed", ready_display)
    baseline_parser = parser_metadata(legacy_parser_snapshot())
    current_parser = current["snapshot"].get("parser", baseline_parser)
    candidate_parser = snapshot.get("parser", baseline_parser) if snapshot else None
    parser_changed = bool(candidate_parser and candidate_parser != current_parser)
    parser_reviewed = not parser_changed
    if parser_changed:
        # A completed offline comparison is not Ground Truth and does not
        # replace the official model evaluation above. Human review must be
        # explicitly recorded; an LLM suggestion can never satisfy this gate.
        for recorded in db.scalars(select(ParserJob.summary_json).where(ParserJob.kind == "comparison",
                ParserJob.status == "completed", ParserJob.candidate_version_id == candidate_parser["version_id"],
                ParserJob.baseline_version_id == current_parser["version_id"])):
            summary = recorded if isinstance(recorded, dict) else {}
            count = summary.get("sample_count")
            if (summary.get("structure_reviewed") is True and summary.get("all_valid_source_spans") is True
                    and type(count) is int and count > 0):
                parser_reviewed = True
                break
        if candidate_parser.get("engine_version") in VENDOR_RULE_ENGINES:
            # A legacy global confirmation cannot qualify generated rules.
            from .parser_workbench import workbench_parser_review_ready
            parser_reviewed = workbench_parser_review_ready(
                db, candidate_parser["version_id"], current_parser["version_id"])
    check("parser_structure_reviewed", parser_reviewed)
    schema = schema_diff(db, crypto, current["snapshot"]["input_schema"]["version_id"],
        snapshot["input_schema"]["version_id"]) if snapshot and same_instructions else {
            "schema_changed": False, "field_diff": [], "compatibility_warnings": []}
    baseline_eval = official_for_hash(db, current["configuration_hash"])
    left_gt = (baseline_eval.summary_json or {}).get("ground_truth") if baseline_eval else None
    right_gt = frozen.get("ground_truth") if frozen else None
    explanations_changed = bool(snapshot and snapshot.get("signature_explanations") != current["snapshot"].get("signature_explanations"))
    return {"candidate_test_run_id": run.id, "candidate_name": run.name, "candidate": snapshot,
        "candidate_configuration_hash": run.configuration_hash, "current": current,
        "checks": checks, "eligible": all(c["passed"] for c in checks), **schema,
        "evaluation": official_document(evaluation), "baseline_evaluation": official_document(baseline_eval),
        "parser_changed": parser_changed,
        "signature_explanations_changed": explanations_changed,
        "comparable": bool(left_gt and right_gt and left_gt.get("comparison_key") and
            left_gt.get("comparison_key") == right_gt.get("comparison_key") and baseline_eval.metrics_version == evaluation.metrics_version)}


def promote(db, crypto, settings, payload, actor):
    write_lock(db)
    ensure_baseline(db, crypto, settings)
    review = preflight(db, crypto, settings, payload.candidate_test_run_id)
    if review["current"]["configuration_hash"] != payload.expected_production_configuration_hash:
        fail("production_configuration_changed")
    # Replaying the currently applied evaluation is a read of the completed
    # operation, even if its retired method cannot qualify a new promotion.
    prior = db.scalar(select(ProductionPromotion).where(ProductionPromotion.kind == "promotion")
        .order_by(ProductionPromotion.created_at.desc(), ProductionPromotion.id.desc()).limit(1))
    if (prior and not review["current"].get("configuration_warning") and review["evaluation"]
            and prior.source_test_run_id == payload.candidate_test_run_id
            and prior.evaluation_id == review["evaluation"]["id"]
            and prior.configuration_hash == review["current"]["configuration_hash"]):
        db.commit()
        return {"id": prior.id, "configuration_hash": prior.configuration_hash, "source_test_run_id": prior.source_test_run_id}
    if not review["eligible"]:
        fail("candidate_not_eligible_for_promotion")
    if review["schema_changed"] and not payload.acknowledge_schema_change:
        fail("schema_change_ack_required")
    snapshot = review["candidate"]
    config = db.get(AgentConfiguration, 1)
    if config is None:
        config = AgentConfiguration(id=1, revision=0)
        db.add(config)
    for profile in db.scalars(select(VLLMProfile).where(VLLMProfile.status == "production")):
        profile.status = "verified"
    db.flush()
    db.get(VLLMProfile, snapshot["primary"]["profile_id"]).status = "production"
    config.production_verifier_profile_id = snapshot["verifier"]["profile_id"]
    config.production_evidence_editor_enabled = snapshot["evidence_editor"]["enabled"]
    editor = snapshot["evidence_editor"]
    config.production_evidence_editor_profile_id = None if editor.get("method") == "embedding" else editor["profile_id"]
    config.revision += 1
    policy = db.get(PromptPolicyState, 1)
    policy.active_version_id = snapshot["prompt"]["policy_version_id"]
    policy.revision += 1
    schema = get_schema_state(db, crypto)
    if schema.active_version_id != snapshot["input_schema"]["version_id"]:
        activate_schema_version(db, crypto, snapshot["input_schema"]["version_id"], schema.revision, actor)
    activate_parser_version(db, snapshot.get("parser", {}).get("version_id", BASELINE_ID))
    activate_explanations(db, crypto, snapshot.get("signature_explanations", {}).get("version_id"))
    row = ProductionPromotion(kind="promotion", source_test_run_id=payload.candidate_test_run_id,
        evaluation_id=review["evaluation"]["id"], previous_configuration_hash=review["current"]["configuration_hash"],
        configuration_hash=review["candidate_configuration_hash"], snapshot_json=snapshot, actor_id=actor)
    db.add(row)
    db.flush()
    record_change(db, category="promotion", actor=actor, action="promote_production", resource_type="production_configuration",
        resource_id=row.id, before=review["current"]["snapshot"], after=snapshot)
    db.add(AccessAudit(actor_kind="admin_session", actor_id=actor, action="promote_production",
        resource_type="production_configuration", resource_id=row.id))
    # Catch accidental drift before committing all six components.
    if configuration_digest(live_snapshot(db, crypto, settings)) != row.configuration_hash:
        fail("promotion_snapshot_mismatch")
    db.commit()
    return {"id": row.id, "configuration_hash": row.configuration_hash, "source_test_run_id": row.source_test_run_id}
