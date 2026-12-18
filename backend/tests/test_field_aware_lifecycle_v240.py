"""Synthetic admission and approval tests for field-aware source boundaries."""
from copy import deepcopy
import uuid

import pytest

from app.agent import (
    legacy_prompts_v239, legacy_prompts_v240, legacy_prompts_v241, legacy_prompts_v242,
    legacy_prompts_v243, legacy_prompts_v244, legacy_prompts_v245, legacy_prompts_v246, legacy_prompts_v247, legacy_prompts_v248, legacy_prompts_v249, legacy_prompts_v250, legacy_prompts_v251, prompts,
)
from app.agent import evidence_pipeline_v239 as previous
from app.agent import evidence_pipeline_v240 as candidate_pipeline
from app.agent import evidence_pipeline_v242, evidence_pipeline_v243
from app.models import Analysis, TestRun as Run, VLLMProfile
from app.services.candidate_configurations import verify_configuration
from app.services.evidence_relation_dispatch_v240 import empty_relations, validate_saved_relations
from app.services.prompt_snapshots import load_analysis_prompt
import test_candidate_configurations as candidate_cases
from test_mixed_evidence_relations_v238 import relations, result
from test_production_promotion import BASE, qualified


pytestmark = pytest.mark.usefixtures("registered_vllm_target", "legacy_evidence_editor_admissions")
candidate = candidate_cases.candidate


def test_candidate_manifest_preserves_previous_bytes_and_role_text():
    before, after = previous.pipeline_artifact(), candidate_pipeline.pipeline_artifact()
    assert before["sha256"] == "0ce48077e0827bbad4810dc927e19755e6197c403f248b49590704b8fb485377"
    assert after["version"] == "evidence-pipeline-v20"
    assert after["input_version"] == "agent-input-v5"
    assert after["source_catalog_version"] == before["source_catalog_version"] == "evidence-selection-v5"
    assert after["relations_version"] == before["relations_version"] == "evidence-relations-v2"
    assert set(before["files"].items()) < set(after["files"].items())
    assert {"source_blocks_v240.py", "input_builder_v240.py"} <= set(after["files"])
    assert legacy_prompts_v240.build_role_instructions("Synthetic policy") == legacy_prompts_v239.build_role_instructions("Synthetic policy")
    assert candidate_pipeline.pipeline_for_rules(previous.RULES_VERSION) == before
    with pytest.raises(ValueError, match="evidence_pipeline_snapshot_invalid"):
        candidate_pipeline.validate_pipeline_snapshot(before, candidate_pipeline.RULES_VERSION)


@pytest.mark.parametrize("rules", [legacy_prompts_v240, legacy_prompts_v246, legacy_prompts_v247, legacy_prompts_v248, legacy_prompts_v249, legacy_prompts_v250, legacy_prompts_v251])
def test_explicit_test_pins_candidate_and_default_keeps_v239(client, candidate, event_payload, monkeypatch, rules):
    production = client.get(BASE).json()
    with client.app.state.session_factory() as db:
        db.get(VLLMProfile, candidate["primary_profile_id"]).is_test = True
        db.commit()
    with monkeypatch.context() as patch:
        patch.setattr(prompts, "TEST_CANDIDATE_RULES", rules)
        explicit = candidate_cases.direct(client, {**event_payload, "vendor_score": 2}, candidate)
    implicit = client.post("/api/v1/test-runs", json={"name": "Default source boundary fixture",
        "idempotency_key": str(uuid.uuid4()), "event": event_payload})
    assert explicit.status_code == implicit.status_code == 202
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        for response, expected in ((explicit, rules), (implicit, legacy_prompts_v239)):
            admitted = response.json()
            run = db.get(Run, admitted["id"])
            row = db.get(Analysis, admitted["items"][0]["analysis_id"])
            prompt = load_analysis_prompt(run, crypto)
            assert prompt.fixed_rules_version == expected.FIXED_RULES_VERSION
            assert prompt.primary_instructions.startswith(expected.FIXED_INSTRUCTIONS)
            assert prompt.verifier_instructions.startswith(expected.FIXED_INSTRUCTIONS)
            assert load_analysis_prompt(row, crypto) == prompt
            assert verify_configuration(run, crypto, row)["evidence_pipeline"] == prompt.evidence_pipeline
    assert client.get(BASE).json() == production


@pytest.mark.parametrize("rules", [legacy_prompts_v239, legacy_prompts_v240, legacy_prompts_v241,
                                    legacy_prompts_v242, legacy_prompts_v243, legacy_prompts_v244, legacy_prompts_v245, legacy_prompts_v246, legacy_prompts_v247, legacy_prompts_v248, legacy_prompts_v249, legacy_prompts_v250, legacy_prompts_v251])
def test_official_test_approval_keeps_its_own_rules(client, event_payload, candidate, monkeypatch, rules):
    before = client.get(BASE).json()
    with monkeypatch.context() as patch:
        patch.setattr(prompts, "TEST_CANDIDATE_RULES", rules)
        run = qualified(client, event_payload, candidate)
    assert run["configuration_snapshot"]["prompt"]["fixed_rules_version"] == rules.FIXED_RULES_VERSION
    assert client.get(BASE).json() == before
    review = client.get(f"{BASE}/preflight/{run['id']}")
    assert review.status_code == 200 and review.json()["eligible"] is True, review.text
    promotion = client.post(f"{BASE}/promote", json={"candidate_test_run_id": run["id"],
        "expected_production_configuration_hash": before["configuration_hash"], "acknowledge_schema_change": True})
    assert promotion.status_code == 200, promotion.text
    approved = client.get(BASE).json()
    assert approved["configuration_hash"] == run["configuration_hash"]
    assert approved["snapshot"]["prompt"]["fixed_rules_version"] == rules.FIXED_RULES_VERSION


def test_capture_candidate_preserves_frozen_manifests_and_shares_observational_instructions():
    old = evidence_pipeline_v242.pipeline_artifact()
    new = evidence_pipeline_v243.pipeline_artifact()
    assert old["sha256"] == "6706d5cc581d6a3e7d19067acf0295780b59e02b9dfea37f60a0ed4592fd9fbf"
    assert evidence_pipeline_v243.pipeline_for_rules(legacy_prompts_v242.FIXED_RULES_VERSION) == old
    assert set(old["files"].items()) < set(new["files"].items())
    assert new["input_version"] == "agent-input-v8"
    assert new["source_catalog_version"] == old["source_catalog_version"]
    assert new["relations_version"] == old["relations_version"]
    with pytest.raises(ValueError, match="evidence_pipeline_snapshot_invalid"):
        evidence_pipeline_v243.validate_pipeline_snapshot(old, legacy_prompts_v243.FIXED_RULES_VERSION)
    primary, verifier = legacy_prompts_v243.build_role_instructions("Synthetic policy")
    for text in (primary, verifier):
        assert text.startswith(legacy_prompts_v243.FIXED_INSTRUCTIONS)
        assert "JSON 값은 키와 요청 문맥에서 맡는 역할" in text
        assert "집계 함수(count(*))나 필터 구분자(|)" in text
        assert "요청 근거가 뒷받침하는 보안 의미" in text
        assert "request_tail_submitted" in text
    assert primary.endswith(legacy_prompts_v242.PRIMARY_ROLE)
    assert verifier.endswith(legacy_prompts_v242.VERIFIER_ROLE)


def test_field_aware_results_reuse_existing_relation_validation_without_mutation():
    value = result()
    value["policy"]["fixed_rules_version"] = candidate_pipeline.RULES_VERSION
    before = deepcopy(value)
    assert validate_saved_relations(relations(), value) == relations()
    assert empty_relations(value) == {"version": "evidence-relations-v2", "groups": []}
    assert value == before
