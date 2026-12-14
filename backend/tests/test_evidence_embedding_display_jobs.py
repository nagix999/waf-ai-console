"""Verify source-bound automatic display with an offline embedding transport."""

import json
import math
from threading import Event

import pytest

from app.models import Analysis, EvidenceDisplayJob, InternalEgressTarget
from app.services import bge_embedding_client, evidence_embedding_display_jobs as jobs
from app.services.concurrency import lock_configuration, release, try_reserve
from app.services.core_result_response import build_response_result
from app.services.evidence_display_worker_embeddings import _run_display_job
from test_evidence_embedding_comparison_api import (
    embedding_mock, profile_action, register_profile, save_completed_analysis,
)
from test_core_evidence_meaning_groups import two_role_same_excerpt
from test_validation_data import key, login


def queue(client, event_payload, *, legacy=False, result=None, relations=None):
    analysis_id, _, original = save_completed_analysis(client, event_payload, key(client), legacy=legacy,
                                                       result=result, relations=relations)
    login(client)
    profile = register_profile(client, threshold=0.98)
    verified = profile_action(client, profile, "verify")
    assert verified.status_code == 200 and verified.json()["verification_status"] == "verified"
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        snapshot = jobs.capture_embedding_profile(db, crypto, profile["id"])
        assert snapshot.threshold == 0.85  # Run threshold does not come from the probe profile.
        row = jobs.pin_job(db, crypto, db.get(Analysis, analysis_id), snapshot)
        identifier = row.id
        db.commit()
    return analysis_id, identifier, original


def process(client, job_id):
    owner = "synthetic-embedding-display"
    with client.app.state.session_factory() as db:
        assert jobs.claim_next(db, owner) == job_id
    jobs.process_job(client.app.state.session_factory, client.app.state.crypto, job_id, owner)


def test_automatic_production_display_uses_reserved_capacity_with_test_slot_full(
        client, event_payload, registered_vllm_target, embedding_mock):
    analysis_id, job_id, _ = queue(client, event_payload)
    sessions, crypto = client.app.state.session_factory, client.app.state.crypto
    server, owner = "10.0.0.10:8000", "synthetic-production-display"
    with sessions() as db:
        config = lock_configuration(db)
        config.server_limits = {server: 2}
        config.production_reservations = {server: 1}
        db.get(Analysis, analysis_id).analysis_purpose = "production"
        db.commit()
        assert jobs.claim_next(db, owner) == job_id
        engine = db.get_bind()
    token = try_reserve(engine, server, 120)
    assert token and try_reserve(engine, server, 120) is None
    try:
        _run_display_job(sessions, crypto, job_id, owner, stop=Event())
        with sessions() as db:
            assert db.get(EvidenceDisplayJob, job_id).status == "completed"
        assert len(embedding_mock[0]) == 2  # Profile probe and automatic comparison.
    finally:
        release(engine, token)


@pytest.mark.parametrize("legacy", [False, True], ids=["current", "earlier-relations"])
def test_automatic_job_batches_explanations_and_matches_highest_scores_first(
        client, event_payload, registered_vllm_target, embedding_mock, monkeypatch, legacy):
    analysis_id, job_id, original = queue(client, event_payload, legacy=legacy)
    degrees = (0, 20, 18, 30)
    items = original["evidence"]
    interpretations = [item["interpretation_ko"] for item in items]
    angles = dict(zip(interpretations, map(math.radians, degrees), strict=True))
    calls = []

    async def embed(connection, texts):
        calls.append(list(texts))
        assert connection.profile_fingerprint and connection.base_url == "http://10.0.0.10:8000/v1"
        return [[math.cos(angles[text]), math.sin(angles[text])] for text in texts]

    monkeypatch.setattr(bge_embedding_client, "embed_texts", embed)
    crypto = client.app.state.crypto
    with client.app.state.session_factory() as db:
        pending = jobs.read_embedding_result(db, crypto, db.get(Analysis, analysis_id))
        assert pending["status"] == "pending" and pending["comparisons"] == [] and calls == []
    process(client, job_id)
    with client.app.state.session_factory() as db:
        analysis = db.get(Analysis, analysis_id)
        saved = jobs.read_embedding_result(db, crypto, analysis)
        assert saved["status"] == "completed" and saved["threshold"] == 0.85
        assert saved["merged_pairs"] == {("e2", "e3"), ("e1", "e4")}
        assert len(saved["comparisons"]) == 4  # Scores for unselected competing pairs are retained.
        assert min(pair["cosine_similarity"] for pair in saved["comparisons"]) == pytest.approx(math.cos(math.radians(30)))
        view = jobs.get_display_view(db, crypto, analysis)
        assert view["status"] == "completed" and view["metadata"]["method"] == "embedding"
        assert view["metadata"]["merged_pair_count"] == 2
        projected = build_response_result(analysis.result_json, view)["result"].model_dump(mode="json")
        assert [item["evidence_id"] for item in projected["evidence"]] == ["e1", "e2"]
        assert projected["evidence"] == items[:2] and projected["verdict"] == original["verdict"]
        assert analysis.result_json == original and analysis.status == "completed"
        job = db.get(EvidenceDisplayJob, job_id)
        assert job.output_ciphertext != crypto.decrypt_text(job.output_ciphertext)
        assert all(text not in crypto.decrypt_text(job.input_ciphertext) for text in interpretations)
        assert set(json.loads(crypto.decrypt_text(job.output_ciphertext))) == {"plan", "comparison"}
    # Only distinct explanations went to the provider, in one batch.
    assert len(calls) == 1 and set(calls[0]) == set(interpretations)


def test_different_required_links_score_but_keep_both_original_explanations(
        client, event_payload, registered_vllm_target, embedding_mock):
    original = two_role_same_excerpt()
    raw = event_payload["payload"].replace("q=test", "q=sample&sort=recent&view=list")
    for item, quote in zip(original["evidence"], ("q=sample", "sort=recent", "q=sample", "view=list"), strict=True):
        start = raw.index(quote)
        item.update(excerpt=quote, source_spans=[{"start": start, "end": start + len(quote)}])
    relations = {"version": "evidence-relations-v2", "groups": [
        {"role": "primary", "representative_evidence_id": "e1", "related_evidence_ids": ["e2"]},
        {"role": "verifier", "representative_evidence_id": "e3", "related_evidence_ids": ["e4"]},
    ]}
    analysis_id, job_id, original = queue(client, {**event_payload, "payload": raw}, result=original, relations=relations)
    requests, _ = embedding_mock
    requests.clear()
    process(client, job_id)
    with client.app.state.session_factory() as db:
        analysis = db.get(Analysis, analysis_id)
        saved = jobs.read_embedding_result(db, client.app.state.crypto, analysis)
        assert saved["comparisons"] == [{"primary_evidence_id": "e1", "verifier_evidence_id": "e3",
                                        "supports": "normal_request", "cosine_similarity": 1.0}]
        assert saved["merged_pairs"] == set()
        assert analysis.result_json == original
    assert requests[0][2]["input"] == [original["evidence"][0]["interpretation_ko"],
                                       original["evidence"][2]["interpretation_ko"]]


@pytest.mark.parametrize("failure, error_code", [
    ("revoke", "display_egress_blocked"), ("timeout", "display_timeout"),
])
def test_automatic_grouping_failure_preserves_analysis_and_records_safe_status(
        client, event_payload, registered_vllm_target, embedding_mock, failure, error_code):
    analysis_id, job_id, original = queue(client, event_payload)
    requests, upstream = embedding_mock
    requests.clear()
    if failure == "revoke":
        with client.app.state.session_factory() as db:
            target = db.query(InternalEgressTarget).one()
            db.delete(target)
            db.commit()
    else:
        upstream["failure"] = failure
    process(client, job_id)
    with client.app.state.session_factory() as db:
        job = db.get(EvidenceDisplayJob, job_id)
        analysis = db.get(Analysis, analysis_id)
        assert job.status == "failed" and job.error_code == error_code
        assert analysis.result_json == original and analysis.status == "completed"
        assert jobs.get_display_view(db, client.app.state.crypto, analysis)["status"] == "fallback"
    assert len(requests) == (0 if failure == "revoke" else 1)
