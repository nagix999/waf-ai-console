"""Bounded diagnostics, deterministic severity and a signature-only retry.

The historical codec is the only acceptance path. Independent checks below
run on rejected JSON and can neither approve a result nor generate evidence.
"""
import json
from types import SimpleNamespace

from pydantic import ValidationError

from . import executor_v238 as previous
from .contracts import AgentVerdict, SignatureRelation, StrictContract, ThreatSeverity
from .contracts_v238 import (
    DecisionCondition, EvidenceDecisionReviewOutput, FlatEvidenceInterpretation,
    SecurityAnalysisOutputV238, SignatureComparison, is_request_content, normalize_duplicate_references,
)
from .evidence_source_policy_v238 import source_support_issues
from .output_schema_v226 import compact_strict_schema
from .structured_json import StructuredJSONRejected, normalize_structured_json


_SEVERITY = {
    "false_positive": ("NONE", "false_positive_requires_none_severity"),
    "inconclusive": ("UNKNOWN", "inconclusive_requires_unknown_severity"),
}
_DIRECTION = {"true_positive": "attack_request", "false_positive": "normal_request"}
_SIGNATURE_ERRORS = frozenset({
    "signature_exact_requires_match", "signature_exact_disallows_mismatch",
    "signature_partial_requires_match_and_mismatch", "signature_mismatch_requires_difference",
    "signature_unknown_requires_reason", "signature_detail_requires_explanation",
})


class SignaturePatch(StrictContract):
    signature_assessment: SignatureComparison


def signature_instructions(base, issues):
    # Only enums and fixed diagnostics are carried across attempts, never
    # provider prose. The event and the original role's policy are unchanged.
    relation = SignatureRelation(base["signature_assessment"]["relation"]).value
    hints = " ".join(previous.CONTRACT_ERRORS[item["type"]][1] for item in issues)
    return (
        "\n\n이번 호출에서는 원문을 다시 대조하고 signature_assessment 객체만 담은 JSON을 반환한다. "
        f"직전 비교는 relation={relation}이었다. {hints} "
        "원문에 없는 차이나 일치점을 만들지 않는다. 기존 관계가 틀렸다면 올바른 관계를 제시한다. "
        "관계가 바뀌면 서버가 전체 분석을 다시 요청한다. 다른 키나 설명은 출력하지 않는다."
    )


def _severity_issue(document):
    threat = document.get("threat_analysis")
    if type(threat) is not dict:
        return None
    try:
        verdict = AgentVerdict(document.get("verdict")).value
        severity = ThreatSeverity(threat.get("severity")).value
    except (TypeError, ValueError):
        return None  # Unknown/missing values are schema errors, never default them.
    if verdict == "true_positive":
        return "true_positive_requires_threat_severity" if severity in ("NONE", "UNKNOWN") else None
    expected, code = _SEVERITY[verdict]
    return code if severity != expected else None


def _issue(code):
    return {"field": previous.CONTRACT_ERRORS[code][0], "type": code}


def _decision_issues(document, catalog):
    verdict = document.get("verdict")
    direction = _DIRECTION.get(verdict) if type(verdict) is str else None
    signature = document.get("signature_assessment")
    if type(signature) is dict and signature.get("relation") == "exact":
        # The nested validator stops at the first of these two constraints.
        if signature.get("matched_points") == []:
            yield "signature_exact_requires_match"
        if signature.get("mismatched_points") or signature.get("uncertainty_ko") is not None:
            yield "signature_exact_disallows_mismatch"
    raw = document.get("evidence")
    if type(raw) is list and len(raw) <= 5:
        try:
            items = [FlatEvidenceInterpretation.model_validate(item) for item in raw]
        except ValidationError:
            items = None  # Ill-typed evidence cannot establish a missing direction.
        if items is not None:
            ids = {item.evidence_id for item in items}
            if len(ids) != len(items):
                yield "evidence_id_repeated"
            if any(not set(item.related_evidence_ids) <= ids for item in items):
                yield "evidence_link_unknown"
            sources = {item["source_id"]: item for item in catalog["items"]}
            unknown = any(item.source_id not in sources for item in items)
            if unknown:
                yield "evidence_source_unavailable"
            forbidden = source_support_issues(SimpleNamespace(evidence=items), catalog,
                                              fixed_rules_version="waf-system-v2.38")
            if forbidden:
                yield "evidence_source_support_forbidden"
            if direction and (not any(item.supports == direction for item in items)
                    or (not unknown and not forbidden and not any(
                        item.supports == direction and is_request_content(sources[item.source_id]["field"])
                        for item in items))):
                yield "decisive_verdict_requires_directional_content"
            if document.get("decision_issue") is not None:
                try:
                    condition = DecisionCondition.model_validate(document["decision_issue"])
                except ValidationError:
                    pass
                else:
                    if not set(condition.evidence_ids) <= ids:
                        yield "decision_evidence_unselected"
    condition = document.get("decision_issue")
    if direction and type(condition) is dict and isinstance(condition.get("missing_condition_ko"), str):
        yield "decisive_verdict_disallows_missing_condition"
    summary = document.get("summary_ko")
    if isinstance(summary, str) and summary.strip().startswith(
            ("정탐입니다", "오탐입니다", "판정을 보류", "현재 분석에서는 정탐", "현재 분석에서는 오탐")):
        yield "summary_must_describe_request"


def _merge(issues, codes):
    result = {}
    for item in [*issues, *(_issue(code) for code in codes if code)]:
        result.setdefault((item["field"], item["type"]), item)
    return list(result.values())[:12]


class RecoveryCodec(previous._TrackingOutputCodec):
    """Fast path for valid outputs. Never recover from a truncated envelope."""

    severity_correction = None
    signature_base = None
    signature_candidate = None

    def schema(self):
        if self.signature_base is not None:
            return compact_strict_schema(SignaturePatch.model_json_schema())
        return super().schema()

    def _decode_patch(self, response):
        self.validation_issues = []
        try:
            content = previous._response_content_for_recovery(response)
            if not isinstance(content, (str, bytes, bytearray)):
                raise StructuredJSONRejected("json_invalid")
            normalized = normalize_structured_json(content)
            patch = SignaturePatch.model_validate(json.loads(normalized.content))
        except StructuredJSONRejected as exc:
            self.validation_issues = [{"field": "$", "type": exc.code}]
            raise ValueError(exc.code) from None
        except (ValidationError, ValueError, TypeError) as exc:
            self.validation_issues = previous._safe_validation_issues(exc, SignaturePatch)
            raise ValueError("signature_patch_invalid") from None
        if patch.signature_assessment.relation != self.signature_base["signature_assessment"]["relation"]:
            self.validation_issues = [{"field": "signature_assessment.relation", "type": "signature_relation_changed"}]
            raise ValueError("signature_relation_changed")
        # No general update/merge. Re-check the entire document, including
        # source permissions, without the initial pass's source deferral.
        merged = {**self.signature_base,
                  "signature_assessment": patch.signature_assessment.model_dump(mode="json")}
        self.defer_source_support_validation = False
        try:
            return super().decode(json.dumps(merged, ensure_ascii=False, separators=(",", ":")))
        finally:
            self.json_normalizations = list(normalized.normalizations)

    def decode(self, response):
        self.severity_correction = None
        self.signature_candidate = None
        if self.signature_base is not None:
            return self._decode_patch(response)
        try:
            return super().decode(response)
        except Exception:
            if not self.structured_output_recovery or self.output_model not in (
                    SecurityAnalysisOutputV238, EvidenceDecisionReviewOutput):
                raise
            content = previous._response_content_for_recovery(response)
            if not isinstance(content, (str, bytes, bytearray)):
                raise
            try:
                normalized = normalize_structured_json(content)
                original = json.loads(normalized.content)
                document, _ = normalize_duplicate_references(original)
                catalog = (json.loads(self.user_input or "{}").get("evidence_candidates")
                           if self.output_model is SecurityAnalysisOutputV238 else None)
                severity = _severity_issue(document)
                codes = [severity]
                if type(catalog) is dict and catalog.get("version") == "evidence-selection-v5":
                    codes.extend(_decision_issues(document, catalog))
                self.validation_issues = _merge(self.validation_issues, codes)
            except (StructuredJSONRejected, ValueError, KeyError, TypeError, AttributeError, RecursionError):
                # Preserve the bounded original error for invalid JSON or context.
                document = None
            if (document is not None and self.output_model is SecurityAnalysisOutputV238
                    and type(catalog) is dict and catalog.get("version") == "evidence-selection-v5"
                    and self.validation_issues and all(issue["type"] in _SIGNATURE_ERRORS
                                                     for issue in self.validation_issues)
                    and document.get("interpretation_conflict") is False
                    and type(document.get("signature_assessment")) is dict
                    and document["signature_assessment"].get("relation") in tuple(SignatureRelation)):
                self.signature_candidate = original
            if document is None or not severity or self.validation_issues != [_issue(severity)]:
                raise
            verdict = document.get("verdict")
            if verdict not in _SEVERITY or (verdict == "false_positive"
                                             and document.get("interpretation_conflict") is not False):
                raise
            expected, code = _SEVERITY[verdict]
            before = original["threat_analysis"]["severity"]
            original["threat_analysis"]["severity"] = expected
            # Re-run the full contract including retained-decision checks and
            # source policy. Never turn a deferred source error into a success.
            try:
                result = super().decode(json.dumps(original, ensure_ascii=False, separators=(",", ":")))
            except Exception:
                self.validation_issues = _merge(self.validation_issues, [severity])
                raise
            finally:
                self.json_normalizations = list(normalized.normalizations)
            if self.deferred_source_support_issues:
                self.validation_issues = [_issue("evidence_source_support_forbidden"), _issue(code)]
                raise ValueError("output_validation_failed") from None
            self.severity_correction = {"type": code, "from": before, "to": expected}
            return result
