"""Code-first authoring and opt-in regrouping, with encrypted checkpoints.

This is draft work only. It never sees held-out inputs or approves collection
scope, framing, expected extraction values, or a Production configuration.
"""
from copy import deepcopy
import asyncio
import json
import time
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ParserWorkbenchJob
from ..parser_rule_schemas import MAX_RULES
from ..parser_rule_schemas_v3 import RuleProposalV3
from . import parser_workbench as common
from . import parser_workbench_v2 as service
from .concurrency import call_slot
from .parser_authoring_preanalysis import authoring_preanalysis
from .parser_authoring_semantics import MATCH_CONTRADICTION_CODE, MATCH_SEMANTICS_POLICY, validate_match_conditions
from .parser_authoring_repair import MATCH_REPAIR_INSTRUCTIONS, MATCH_REPAIR_POLICY, match_repair_context
from .parser_http_drafts_v2 import CODE_FIRST_POLICY as CODE_FIRST_POLICY_V2
from .parser_jobs import safe_failure
from .parser_rule_engine_v4 import inspect_rule, validate_bundle
from .parser_versions import ParserVersionError
from .parser_workbench_diagnostics import WorkbenchOutputError, output_error

POLICY = {"version": "parser-auto-regroup-v1", "max_rounds": 1,
          "max_new_groups": 5, "additional_call_limit": 8}
CODE_FIRST_POLICY = {"version": "parser-http-code-first-v1"}
PROGRESS_VERSION = "parser-authoring-progress-v1"
REGROUP_GUIDANCE = """
실패한 생성용 로그를 공통 수집 구조별로 다시 묶는다. parent_group_id가 다른 로그는 합치지 않는다.
요청 경로/메서드/본문 값/시각/IP나 무작위 boundary 값으로 그룹을 나누지 않는다.
최대 5개 그룹만 제안하고 실제로 구조를 구분할 수 없는 입력은 unclassified_case_ids에 남긴다.
모든 입력을 정확히 한 번 배정한다. 수집 범위와 구분 표기는 제안이며 승인하지 않는다.
"""
_STRUCTURAL_FAILURES = frozenset({"parser_rule_not_matched", "parser_request_not_qualified",
    "parser_prefix_mismatch", "parser_json_invalid", "parser_json_pointer_missing", "parser_json_string_missing",
    "parser_json_value_mismatch", "parser_marker_missing", "parser_marker_ambiguous",
    "parser_regex_no_match", "parser_extraction_empty", "parser_extraction_not_string",
    "parser_terminal_marker_missing", "parser_capture_layout_unrecognized",
    "parser_capture_layout_ambiguous", "parser_separator_structure_unconfirmed",
    "parser_http_observed_fields_mismatch"})


def _http_head_separator(content):
    """Observe only a request at the beginning and its bounded complete head.

    Literal scans are linear, do not cross into the body, and do not rewrite
    the source. A request-looking line later inside arbitrary text establishes
    no HTTP structure. Actual HTTP lines take precedence over stored tokens.
    """
    token_chars = frozenset("!#$%&'*+-.^_`|~0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ")
    for separator in ("\r\n", "\n", "\\r\\n", "\\n", "#015#012", "#012", " /@/ ", "/@/"):
        first, found, _ = content.partition(separator)
        if not found or len(first) > 8192 or "\r" in first or "\n" in first:
            continue
        parts = first.split()
        if len(parts) != 3:
            continue
        method, target, protocol = parts
        version = protocol[5:].split(".") if protocol.startswith("HTTP/") else []
        if (not 2 <= len(method) <= 16 or not all("A" <= char <= "Z" for char in method)
                or not 1 <= len(version) <= 2
                or any(not 1 <= len(part) <= 3 or not all("0" <= char <= "9" for char in part) for part in version)
                or not (target.startswith(("/", "http://", "https://")) or target == "*"
                        or method == "CONNECT" and ":" in target)):
            continue
        cursor = len(first) + len(separator)
        for _ in range(257):
            if cursor > 16384:
                break
            end = content.find(separator, cursor)
            if end < 0:
                break
            line = content[cursor:end]
            if not line:
                return separator
            name, colon, value = line.partition(":")
            if (not colon or not 1 <= len(name) <= 256 or any(char not in token_chars for char in name)
                    or "\r" in value or "\n" in value):
                break
            cursor = end + len(separator)
    return None


def _has_request_line(content):
    return _http_head_separator(content) is not None


def structure_key(raw, *, content_scope=None):
    """Bounded observations of structure, never request-specific values.

    The key is used only to reject value-only partitions. It is not proof that
    proposed framing/scope is correct and is never stored in plaintext.
    """
    text = raw[:65536]
    kind, keys, texts = "text", (), [("", text)]
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        value = None
    if isinstance(value, dict):
        kind, keys = "json_object", tuple(sorted(value)[:128])
        texts = [(key, part[:8192]) for key, part in value.items() if isinstance(part, str)][:32]
    elif isinstance(value, list):
        kind = "json_array"
    heads = []
    if content_scope != "body_only":
        for key, content in texts:
            separator = _http_head_separator(content)
            if separator is not None:
                heads.append((key, separator))
    return kind, keys, bool(heads), any(content.lstrip().startswith("--") for _, content in texts), tuple(sorted(heads))


def qualified(diagnostic):
    return (diagnostic.get("match", {}).get("status") == "matched"
        and diagnostic.get("extraction", {}).get("status") == "success"
        and diagnostic.get("recognition", {}).get("status") == "qualified"
        and diagnostic.get("source", {}).get("valid") is True)


def case_result(sample, diagnostic, case_map):
    from .parser_workbench_progress import CODES, WARNING_CODES

    details = [(key, diagnostic.get(key, {})) for key in ("match", "extraction", "recognition")]
    code = next((part.get("code") for _, part in details if part.get("status") in {
        "not_matched", "error", "failed"}), "parser_rule_qualified" if qualified(diagnostic) else "parser_source_invalid")
    match_code = diagnostic.get("match", {}).get("code", "unrecorded_error")
    if diagnostic.get("match", {}).get("status") != "matched":
        failed = next((item for item in diagnostic.get("match", {}).get("checks", [])
                       if item.get("matched") is False), None)
        if failed and match_code == "parser_rule_not_matched":
            detail = failed.get("code")
            match_code = detail if detail not in {None, "parser_rule_not_matched"} else {
                "starts_with": "parser_prefix_mismatch", "json_equals": "parser_json_value_mismatch",
                "json_string_exists": "parser_json_string_missing", "marker_pair_exists": "parser_marker_missing",
                "regex_match": "parser_regex_no_match"}.get(failed.get("kind"), match_code)
    codes = {"match_code": match_code,
             "extraction_code": diagnostic.get("extraction", {}).get("code", "unrecorded_error"),
             "recognition_code": diagnostic.get("recognition", {}).get("code", "unrecorded_error")}
    return {"case_id": case_map[sample["case_id"]], "status": "passed" if qualified(diagnostic) else "failed",
        "match_status": diagnostic.get("match", {}).get("status", "unknown"),
        "extraction_status": diagnostic.get("extraction", {}).get("status", "unknown"),
        "recognition_status": diagnostic.get("recognition", {}).get("status", "unknown"),
        "source_valid": diagnostic.get("source", {}).get("valid") is True, "code": code,
        **{key: value if isinstance(value, str) and value in CODES else "unrecorded_error" for key, value in codes.items()},
        "warning_codes": list(dict.fromkeys(value for value in (diagnostic.get("parsed") or {}).get("warnings", [])
                                            if isinstance(value, str) and value in WARNING_CODES))[:12]}


class AutoAuthoring:
    def __init__(self, engine, crypto, identifier, owner, profile, key, document, check):
        from . import parser_workbench_jobs as worker
        from . import parser_workbench_jobs_v2 as legacy
        self.worker, self.legacy = worker, legacy
        self.engine, self.crypto, self.identifier, self.owner = engine, crypto, identifier, owner
        self.profile, self.key, self.document, self.check = profile, key, document, check
        self.code_first = document.get("rule_contract_version") in (7, 8, 9)
        self.match_semantics = document.get("rule_contract_version") in (8, 9)
        self.match_repair = document.get("rule_contract_version") == 9
        self.code_first_policy = CODE_FIRST_POLICY_V2 if self.match_repair else CODE_FIRST_POLICY
        self.automatic_enabled = not self.code_first or document.get("auto_regroup_failed") is True
        self.automatic_policy = deepcopy(POLICY) if self.automatic_enabled else None
        self.proposal_source = "model"
        self.aliases = {identifier: alias for alias, identifier in document["case_map"].items()}
        self.samples = {sample["case_id"]: sample for sample in document["samples"]}
        self.originals = {group["group_id"]: deepcopy(group) for group in document["groups"]}
        self.initial_limit = len(self.originals) + 2
        self.attempt, self.wire_details = None, {}
        self.progress = {"schema_version": "parser-workbench-result-v2", "kind": "rule_generation",
            "request_hash": common.digest(document), "groups": [], "group_attempts": [],
            "unclassified_case_ids": document.get("unclassified_case_ids", []), "failed": False,
            "automatic_regroup_policy": self.automatic_policy, "replaced_group_ids": [], "regroup_history": [],
            "_auto_state": {"phase": "initial", "initial_done": [], "initial_repairs": 0,
                "auto_repairs": 0, "regroup_attempted": False, "authoring_results": {}, "children": [],
                "authoring_result_hashes": {}, "decisions": [], "regrouped_group_count": 0,
                "retained_rechecks": [], "retained_rechecks_done": []}}
        if self.code_first:
            self.progress["code_first_policy"] = deepcopy(self.code_first_policy)
        if self.match_semantics:
            self.progress["match_semantics_policy"] = deepcopy(MATCH_SEMANTICS_POLICY)
        if self.match_repair:
            self.progress["match_repair_policy"] = deepcopy(MATCH_REPAIR_POLICY)
        with Session(engine) as db:
            job = db.scalar(select(ParserWorkbenchJob).where(*worker._owned(identifier, owner)))
            if job is None:
                raise ParserVersionError("parser_workbench_lease_lost")
            self.call_count, self.call_limit = job.metadata_json.get("call_count", 0), job.metadata_json.get("call_limit", 0)
            if (document.get("workbench_id") != job.workbench_id
                    or document.get("automatic_regroup_policy") != self.automatic_policy
                    or self.code_first and (document.get("code_first_policy") != self.code_first_policy
                        or type(document.get("auto_regroup_failed")) is not bool)
                    or self.match_semantics and document.get("match_semantics_policy") != MATCH_SEMANTICS_POLICY
                    or self.match_repair and document.get("match_repair_policy") != MATCH_REPAIR_POLICY
                    or self.call_limit != self.initial_limit + (POLICY["additional_call_limit"] if self.automatic_enabled else 0)):
                raise ParserVersionError("parser_workbench_frozen_request_mismatch")
            workbench = common.get_session(db, job.workbench_id)
            _, current_state = common.documents(workbench, crypto)
            baseline = service.get_version(db, workbench.baseline_version_id)
            baseline_bundle = service._reader()(baseline, crypto) or {}
            self.baseline_ids = {rule["rule_id"] for rule in baseline_bundle.get("rules", [])}
            self.base_rule_count = len(self.baseline_ids | {
                group.get("rule_id", group["group_id"]) for group in current_state.get("groups", [])})
            previous = common._decrypt(crypto, job.result_ciphertext) if job.result_ciphertext else None
        if previous is not None:
            if (previous.get("schema_version") != self.progress["schema_version"]
                    or previous.get("request_hash") != self.progress["request_hash"]
                    or previous.get("automatic_regroup_policy") != self.automatic_policy
                    or previous.get("code_first_policy") != (self.code_first_policy if self.code_first else None)
                    or previous.get("match_semantics_policy") != (MATCH_SEMANTICS_POLICY if self.match_semantics else None)
                    or previous.get("match_repair_policy") != (MATCH_REPAIR_POLICY if self.match_repair else None)
                    or previous.get("kind") != "rule_generation"):
                raise ParserVersionError("parser_workbench_frozen_request_mismatch")
            self.progress = previous
        self.state = self.progress["_auto_state"]
        if (self.state.get("phase") not in {"initial", "regroup", "children", "done"}
                or any(type(self.state.get(key)) is not int or not 0 <= self.state[key] <= 2
                       for key in ("initial_repairs", "auto_repairs"))
                or not set(self.state.get("initial_done", [])) <= set(self.originals)):
            raise ParserVersionError("parser_workbench_frozen_request_mismatch")
        self.groups = ({group["group_id"]: group for group in self.progress["groups"]}
                       if previous is not None else deepcopy(self.originals))
        known = {identifier for group in self.originals.values() for identifier in group["case_ids"]}
        members = [identifier for group in self.groups.values() for identifier in group["case_ids"]]
        if (set(members) != known or len(members) != len(set(members))
                or self.document["state_group_count"] - len(self.originals) + len(self.groups) > common.MAX_GROUPS):
            raise ParserVersionError("parser_workbench_frozen_request_mismatch")
        self.attempts = {record["group_id"]: record for record in self.progress["group_attempts"]}

    def persist(self):
        self.check()
        self.progress["groups"] = list(self.groups.values())
        self.progress["group_attempts"] = list(self.attempts.values())
        self.legacy._persist_progress(self.engine, self.crypto, self.identifier, self.owner, self.progress)

    def live(self, phase, group=None, cases=None, *, persist=True):
        previous = self.progress.get("live_progress") or {}
        cases = deepcopy(cases if cases is not None else previous.get("cases", []))
        passed = sum(case["status"] == "passed" for case in cases)
        failed = sum(case["status"] == "failed" for case in cases)
        total_groups = len(self.groups or self.originals)
        self.progress["live_progress"] = {"schema_version": PROGRESS_VERSION,
            "sequence": previous.get("sequence", 0) + 1, "phase": phase,
            "group_id": group["group_id"] if group else None,
            "group_index": min(total_groups, list(self.groups or self.originals).index(group["group_id"]) + 1)
                if group and group["group_id"] in (self.groups or self.originals) else 0,
            "group_total": total_groups, "attempt": 0 if self.code_first and self.proposal_source == "code"
                else self.attempt or previous.get("attempt", 0),
            "checked": passed + failed, "total": len(cases), "passed": passed, "failed": failed,
            "cases": cases, "regrouped_group_count": self.state["regrouped_group_count"],
            "remaining_call_budget": max(0, self.call_limit - self.call_count)}
        if self.code_first:
            self.progress["live_progress"]["proposal_source"] = self.proposal_source
        if persist:
            self.persist()

    async def call(self, inputs, instructions, model, phase, group=None, feedback=None, record=None):
        self.proposal_source = "model"
        text = self.worker._correction_payload(self.profile, inputs, instructions, feedback)
        self.attempt = self.worker._reserve_call(self.engine, self.identifier, self.owner)
        self.call_count, self.wire_details = self.attempt, {}
        if record is not None:
            record["calls"].append(self.attempt)
        self.live(phase, group, [])
        token = self.worker._response_diagnostics.set(None)
        try:
            async with call_slot(self.engine, self.profile, self.check, timeout_seconds=self.profile.timeout_seconds + 5):
                value = await self.worker.request_completion(self.profile, self.key, text, instructions, model, self.check)
            self.check()
            return value
        finally:
            self.wire_details = self.worker._response_diagnostics.get() or {}
            self.worker._response_diagnostics.reset(token)

    def record(self, record, error, stage, group, correction, proposal=None):
        if self.attempt is None:
            return
        index = list(self.groups).index(group["group_id"]) + 1 if group and group["group_id"] in self.groups else None
        entry = {"attempt": self.attempt, "stage": error.stage if error else stage,
            "code": error.code if error else "ok", "correction": correction,
            "output_limit": self.profile.max_output_tokens, **self.wire_details}
        if index is not None:
            entry["group_index"] = index
        if error:
            entry.update(issues=error.issues, failed_sample_ids=error.failed_sample_ids)
        self.worker._record_attempt(self.engine, self.identifier, self.owner, entry)
        detail = {**entry, "proposal": proposal, "failed_sample_ids": [self.document["case_map"].get(i, i)
            for i in error.failed_sample_ids] if error else []}
        if self.code_first:
            detail["proposal_source"] = "model"
        if error:
            detail["issues"] = error.issues
            for key in ("case_checks", "match_checks", "match_coverage"):
                value = getattr(error, key, None)
                if value:
                    detail[key] = deepcopy(value)
                    if key != "match_coverage":
                        for item in detail[key]:
                            item["sample_id"] = self.document["case_map"].get(item["sample_id"], item["sample_id"])
            record["_feedback"] = {"code": error.code, "stage": error.stage,
                "issues": error.issues, "previous_rule": proposal,
                "failed_sample_ids": error.failed_sample_ids, "case_checks": error.case_checks,
                "match_checks": error.match_checks, "match_coverage": error.match_coverage}
        else:
            record.pop("_feedback", None)
        record["attempts"].append(detail)

    async def _inspection_checks(self, group, samples):
        return None

    async def inspect(self, group, samples, *, phase="checking"):
        from .parser_match_diagnostics import diagnose_rule_match, summarize_rule_match
        envelope = validate_bundle(service._bundle([group], validate=False))["rules"][0]
        proposal = group["rule"]
        match_definition = {**{key: proposal[key] for key in (
            "name", "match", "extract", "capture", "reason_ko", "limitations_ko")},
            "schema_version": "parser-rule-proposal-v1"}
        check_sample = await self._inspection_checks(group, samples)
        rows, issues, failed, case_checks, match_checks = [], [], [], [], []
        self.state["authoring_results"].pop(group["group_id"], None)
        self.state["authoring_result_hashes"].pop(group["group_id"], None)
        pending = [{"case_id": self.document["case_map"][sample["case_id"]], "status": "pending"} for sample in samples]
        self.live(phase, group, pending)
        checkpoint = time.monotonic()
        for index, sample in enumerate(samples):
            self.check()
            diagnostic = inspect_rule(sample["raw_payload"], envelope, waf_vendor=sample["waf_vendor"])
            extra_issues = check_sample(sample, diagnostic) if check_sample else []
            row = case_result(sample, diagnostic, self.document["case_map"])
            rows.append(row)
            pending[index] = row
            if not qualified(diagnostic):
                if len(failed) < 8:
                    failed.append(sample["case_id"])
                    try:
                        case_checks.append(self.legacy._authoring_case_check(sample["case_id"], diagnostic))
                        if diagnostic["match"]["status"] == "not_matched":
                            match_checks.extend({"sample_id": sample["case_id"], **item}
                                for item in diagnose_rule_match(sample["raw_payload"], match_definition))
                    except Exception:
                        pass
                extra_codes = {item["type"] for item in extra_issues}
                for field in ("match", "extraction", "recognition"):
                    detail = diagnostic[field]
                    if detail["status"] in {"not_matched", "error", "failed"} and detail["code"] not in extra_codes:
                        extra_issues.append({"field": field, "type": detail["code"]})
                for item in extra_issues:
                    if item not in issues and len(issues) < 12:
                        issues.append(item)
            if (index + 1) % 5 == 0 or time.monotonic() - checkpoint >= 0.25:
                self.live(phase, group, pending)
                checkpoint = time.monotonic()
                await asyncio.sleep(0)
        self.state["authoring_results"][group["group_id"]] = rows
        self.state["authoring_result_hashes"][group["group_id"]] = common.digest(proposal)
        self.live(phase, group, rows)
        if failed:
            try:
                coverage = summarize_rule_match(samples, match_definition)
            except Exception:
                coverage = None
            raise WorkbenchOutputError("parser_workbench_authoring_failed", "authoring", previous_rule=proposal,
                failed_sample_ids=failed, issues=issues, case_checks=case_checks,
                match_checks=match_checks[:64], match_coverage=coverage)

    def completed(self, identifier):
        group, record = self.groups.get(identifier, {}), self.attempts.get(identifier, {})
        rows = self.state["authoring_results"].get(identifier, [])
        return bool(group.get("rule") and group.get("generation_status") == "generated"
            and record.get("status") == "generated" and len(rows) == len(group["case_ids"])
            and {row["case_id"] for row in rows} == set(group["case_ids"])
            and all(row["status"] == "passed" and row["source_valid"] is True for row in rows)
            and self.state["authoring_result_hashes"].get(identifier) == common.digest(group["rule"]))

    async def code_draft(self, group, samples, record):
        """Inspect a deterministic draft without reserving a provider call.

        The journal precedes inspection so a worker interruption can repeat the
        local check, rather than turning that checkpoint into a model request.
        A rejected draft is only a proposal; fallback still gets every sample.
        """
        if not self.code_first or record.get("code_checked"):
            return False
        self.proposal_source, self.attempt = "code", None
        pending = record.get("code_draft_pending")
        if pending:
            proposal = pending.get("proposal")
            if (not isinstance(proposal, dict) or pending.get("proposal_hash") != common.digest(proposal)
                    or pending.get("case_ids") != group["case_ids"]):
                raise ParserVersionError("parser_workbench_frozen_request_mismatch")
        else:
            rows = [{"case_id": self.document["case_map"][sample["case_id"]], "status": "pending"}
                    for sample in samples]
            self.live("checking", group, rows)
            self.check()
            try:
                if self.match_repair:
                    from .parser_http_drafts_v2 import compile_http_draft_v2 as compile_http_draft
                else:
                    from .parser_http_drafts import compile_http_draft
                compiled = await asyncio.to_thread(compile_http_draft, samples, group)
            except Exception:
                # Optional local candidate discovery must not discard the
                # admitted originals or expose a parser/source exception.
                compiled = None
            self.check()
            if compiled is None:
                record["code_checked"] = True
                record["code_draft_outcome"] = "not_applicable"
                self.persist()
                return False
            proposal = compiled.get("proposal") if isinstance(compiled, dict) else None
            if not isinstance(proposal, dict):
                record["code_checked"] = True
                record["code_draft_outcome"] = "rejected"
                self.persist()
                return False
            record["code_draft_pending"] = {"proposal": deepcopy(proposal),
                "proposal_hash": common.digest(proposal), "case_ids": list(group["case_ids"])}
            self.persist()
        try:
            proposal = RuleProposalV3.model_validate(proposal).model_dump(mode="json")
            if self.match_semantics:
                validate_match_conditions(proposal)
            if (group.get("content_scope") not in {"http_request", "http_partial"}
                    or proposal["content_scope"] != group.get("content_scope")):
                raise ValueError("parser_code_draft_scope_protected")
            candidate = {**group, "rule": proposal, "content_scope": proposal["content_scope"],
                         "framing": proposal["framing"], "proposal_source": "code"}
            flags = dict(group.get("format_confirmation") or {"scope": False, "framing": False})
            if group.get("content_scope") != proposal["content_scope"]:
                flags["scope"] = False
            if group.get("framing", {"kind": "none"}) != proposal["framing"]:
                flags["framing"] = False
            candidate["format_confirmation"] = flags
            validate_bundle(service._bundle([candidate], validate=False))
            self.groups[group["group_id"]] = candidate
            await self.inspect(candidate, samples)
        except ParserVersionError:
            raise
        except Exception as exc:
            record["code_checked"] = True
            record["code_draft_outcome"] = "rejected"
            record.pop("code_draft_pending", None)
            # Preserve the actual rejection in encrypted history without
            # manufacturing a provider attempt, usage, or arbitrary error text.
            detail = {"attempt": None, "stage": "authoring", "operation": "code_http_draft",
                "proposal_source": "code", "code": "parser_code_draft_rejected", "failed_sample_ids": []}
            if isinstance(exc, WorkbenchOutputError):
                detail.update(code=exc.code, issues=exc.issues,
                    failed_sample_ids=[self.document["case_map"][alias] for alias in exc.failed_sample_ids])
            record["attempts"].append(detail)
            self.groups[group["group_id"]] = deepcopy(group)
            self.state["authoring_results"].pop(group["group_id"], None)
            self.state["authoring_result_hashes"].pop(group["group_id"], None)
            self.persist()
            return False
        record.update(status="generated", stop_reason="completed", code_checked=True,
                      code_draft_outcome="qualified", proposal_source="code")
        record.pop("code_draft_pending", None)
        record["attempts"].append({"attempt": None, "stage": "authoring", "operation": "code_http_draft",
            "proposal_source": "code", "code": "ok", "proposal": proposal, "failed_sample_ids": []})
        candidate["generation_status"] = "generated"
        self.persist()
        return True

    async def repair_plan(self, group, samples, record, previous):
        """Checkpoint local repair guidance before reserving another model call."""
        previous_hash = common.digest(previous)
        cached = record.get("_match_repair_plan")
        if cached and cached.get("previous_rule_hash") == previous_hash:
            context = cached.get("context")
            if (cached.get("policy") != MATCH_REPAIR_POLICY or cached.get("case_ids") != group["case_ids"]
                    or not isinstance(context, dict) or cached.get("context_hash") != common.digest(context)):
                raise ParserVersionError("parser_workbench_frozen_request_mismatch")
            return deepcopy(context)
        from .parser_http_drafts_v2 import common_http_match_hint
        self.check()
        candidate = await asyncio.to_thread(common_http_match_hint, samples, group)
        self.check()
        context = match_repair_context(previous, candidate)
        record["_match_repair_plan"] = {"policy": deepcopy(MATCH_REPAIR_POLICY),
            "previous_rule_hash": previous_hash, "case_ids": list(group["case_ids"]),
            "context": context, "context_hash": common.digest(context)}
        self.persist()
        return deepcopy(context)

    async def author(self, group, *, automatic=False):
        identifier = group["group_id"]
        # A completed rule checkpoint can precede its queue's done marker.
        # Recover that verified completion without another model reservation.
        if self.completed(identifier):
            if self.code_first:
                self.proposal_source = self.attempts[identifier].get("proposal_source", "model")
            return
        group = deepcopy(group)
        self.groups.setdefault(identifier, group)
        record = self.attempts.setdefault(identifier, {"group_id": identifier, "status": "failed", "attempts": [], "calls": []})
        samples = [self.samples[self.aliases[i]] for i in group["case_ids"]]
        if await self.code_draft(group, samples, record):
            return
        inputs = {"group": self.legacy._wire_group(group, self.aliases), "samples": samples}
        try:
            observations = authoring_preanalysis(samples)
        except Exception:
            observations = None
        if observations:
            inputs["format_observations"] = observations
        while True:
            correction = bool(record["calls"])
            pending_repair = (self.match_repair and correction
                and record.get("_repair_pending_for_call") == record["calls"][-1])
            repair_key = "auto_repairs" if automatic else "initial_repairs"
            limit = min(self.call_limit, self.state.get("auto_start_count", self.initial_limit) + 8) if automatic else self.initial_limit
            if self.call_count >= limit or correction and not pending_repair and self.state[repair_key] >= 2:
                record["stop_reason"] = "call_limit" if self.call_count >= limit else "shared_repair_budget_exhausted"
                break
            if correction and not pending_repair:
                self.state[repair_key] += 1
                if self.match_repair:
                    record["_repair_pending_for_call"] = record["calls"][-1]
                self.persist()
            saved = record.get("_feedback")
            feedback = WorkbenchOutputError(**saved) if correction and saved else None
            self.attempt, stage, proposal, model_repair = None, "response", None, None
            try:
                instructions = (self.legacy.SEMANTIC_RULE_INSTRUCTIONS if self.match_semantics
                                else self.legacy.FEEDBACK_RULE_INSTRUCTIONS)
                call_inputs = inputs
                if self.match_repair and feedback and feedback.code == MATCH_CONTRADICTION_CODE and feedback.previous_rule:
                    plan = await self.repair_plan(group, samples, record, feedback.previous_rule)
                    call_inputs = {**inputs, "match_repair": plan}
                    instructions = MATCH_REPAIR_INSTRUCTIONS
                value = await self.call(call_inputs, instructions, RuleProposalV3,
                    "correcting" if correction else "regenerating" if automatic else "generating", group, feedback, record)
                proposal = value.model_dump(mode="json")
                if "match_repair" in call_inputs:
                    # This versioned repair accepts only the model's matching
                    # edit. Preserve the actual response separately; a scope
                    # change cannot turn the repair into a body-only escape.
                    preserved = call_inputs["match_repair"]["preserved_fields"]
                    model_repair = {"model_proposal": deepcopy(proposal),
                        "server_preserved_fields": list(preserved)}
                    proposal.update(deepcopy(preserved))
                candidate = {**group, "rule": proposal, "content_scope": proposal["content_scope"], "framing": proposal["framing"]}
                if self.code_first:
                    candidate["proposal_source"] = "model"
                    record["proposal_source"] = "model"
                flags = dict(group.get("format_confirmation") or {"scope": False, "framing": False})
                if group.get("content_scope") != proposal["content_scope"]:
                    flags["scope"] = False
                if group.get("framing", {"kind": "none"}) != proposal["framing"]:
                    flags["framing"] = False
                candidate["format_confirmation"] = flags
                stage = "rule_validation"
                if self.match_semantics:
                    validate_match_conditions(proposal)
                validate_bundle(service._bundle([candidate], validate=False))
                self.groups[identifier] = candidate
                stage = "authoring"
                await self.inspect(candidate, samples)
                record.update(status="generated", stop_reason="completed")
                self.groups[identifier]["generation_status"] = "generated"
                self.record(record, None, stage, group, correction, proposal)
                if model_repair:
                    record["attempts"][-1].update(model_repair)
                self.persist()
                return
            except ParserVersionError as exc:
                if exc.code != "parser_workbench_context_limit":
                    raise
                record["stop_reason"] = "nonrepairable"
                if self.code_first:
                    # This is a local input check, before reservation or
                    # transmission. Keep its cause in encrypted group history
                    # without inventing provider usage or per-case failures.
                    record["attempts"].append({"attempt": None, "stage": "input_budget",
                        "operation": "model_input_budget", "code": exc.code,
                        "proposal_source": "model", "failed_sample_ids": []})
                self.state["decisions"].append({"parent_group_id": identifier, "reason": "context_budget"})
                break
            except Exception as exc:
                if self.attempt is not None and self.attempt not in record["calls"]:
                    record["calls"].append(self.attempt)
                error = WorkbenchOutputError(safe_failure(exc), "transport") if isinstance(exc, (httpx.HTTPError, TimeoutError)) else output_error(exc, stage, RuleProposalV3, proposal)
                self.record(record, error, stage, group, correction, proposal)
                if model_repair and self.attempt is not None:
                    record["attempts"][-1].update(model_repair)
                self.groups[identifier]["generation_status"] = "failed"
                self.persist()
                if not isinstance(exc, ValueError) or error.stage == "transport" or error.code == "parser_workbench_refusal":
                    record["stop_reason"] = "nonrepairable"
                    break
        self.groups[identifier]["generation_status"] = "failed"
        self.persist()

    def candidates(self):
        eligible, passed_by_parent = [], {}
        for identifier in self.originals:
            group, record = self.groups.get(identifier, {}), self.attempts.get(identifier, {})
            rows = self.state["authoring_results"].get(identifier, [])
            if (record.get("status") == "generated" or record.get("stop_reason") == "nonrepairable"
                    or not group.get("rule") or not rows
                    or (record.get("attempts") or [{}])[-1].get("stage") != "authoring"
                    or (record.get("attempts") or [{}])[-1].get("attempt") != (record.get("calls") or [None])[-1]
                    or self.state["authoring_result_hashes"].get(identifier) != common.digest(group["rule"])):
                continue
            failed = [row for row in rows if row["status"] == "failed"]
            passed = [row["case_id"] for row in rows if row["status"] == "passed"]
            if not failed or any(row["code"] not in _STRUCTURAL_FAILURES for row in failed):
                continue
            if group.get("target_rule_id") and not passed:
                self.state["decisions"].append({"parent_group_id": identifier, "reason": "replacement_requires_review"})
                continue
            passed_by_parent[identifier] = passed
            eligible.extend({**self.samples[self.aliases[row["case_id"]]], "parent_group_id": identifier} for row in failed)
        return eligible, passed_by_parent

    def make_partition(self, proposed, samples, passed_by_parent):
        sample_map = {sample["case_id"]: sample for sample in samples}
        validated = service.validate_groups(proposed["groups"], [{**s, "role": "authoring"} for s in samples], proposed["unclassified_case_ids"])
        if len(validated) > POLICY["max_new_groups"]:
            raise ParserVersionError("parser_groups_invalid")
        by_parent = {}
        for group in validated:
            parents = {sample_map[identifier]["parent_group_id"] for identifier in group["case_ids"]}
            if len(parents) != 1:
                raise ParserVersionError("parser_group_membership_invalid")
            by_parent.setdefault(next(iter(parents)), []).append(group)
        for parent_id in passed_by_parent.keys() - by_parent.keys():
            self.state["decisions"].append({"parent_group_id": parent_id, "reason": "no_structural_change"})
        plans = []
        for parent_id, children in by_parent.items():
            parent = self.groups[parent_id]
            passed = passed_by_parent[parent_id]
            failed = {self.aliases[row["case_id"]] for row in self.state["authoring_results"][parent_id] if row["status"] == "failed"}
            used = {identifier for child in children for identifier in child["case_ids"]}
            # Unclassified or omitted failed inputs remain with their original
            # failed group. They never disappear from coverage.
            retained_ids = set(passed) | {self.document["case_map"][identifier] for identifier in failed - used}
            retained = [identifier for identifier in self.originals[parent_id]["case_ids"] if identifier in retained_ids]
            pieces = ([retained] if retained else []) + [[self.document["case_map"][identifier] for identifier in child["case_ids"]] for child in children]
            keys = [{structure_key(self.samples[self.aliases[identifier]]["raw_payload"],
                                   content_scope=parent["rule"]["content_scope"])
                     for identifier in piece} for piece in pieces]
            if len(pieces) < 2 or any(keys[i] & keys[j] for i in range(len(keys)) for j in range(i)):
                self.state["decisions"].append({"parent_group_id": parent_id, "reason": "no_structural_change"})
                continue
            if parent.get("target_rule_id") and not retained:
                continue
            next_count = self.document["state_group_count"] - sum(not plan["retained"] for plan in plans) + sum(len(plan["children"]) for plan in plans) - (not retained) + len(children)
            if next_count > common.MAX_GROUPS:
                self.state["decisions"].append({"parent_group_id": parent_id, "reason": "group_limit"})
                continue
            released = sum(not plan["retained"] and self.groups[plan["parent_group_id"]].get("rule_id") not in self.baseline_ids for plan in plans)
            released += int(not retained and parent.get("rule_id") not in self.baseline_ids)
            if self.base_rule_count - released + sum(len(plan["children"]) for plan in plans) + len(children) > MAX_RULES:
                self.state["decisions"].append({"parent_group_id": parent_id, "reason": "rule_limit"})
                continue
            converted = []
            for index, child in enumerate(children):
                member_ids = {self.document["case_map"][identifier] for identifier in child["case_ids"]}
                members = [identifier for identifier in self.originals[parent_id]["case_ids"] if identifier in member_ids]
                gid = "auto_" + uuid.uuid5(uuid.NAMESPACE_URL, self.identifier + parent_id + common.digest(members)).hex[:24]
                converted.append({**child, "group_id": gid, "case_ids": members,
                    "rule_id": str(uuid.uuid5(uuid.UUID(self.document["workbench_id"]), gid)), "rule_version": 1,
                    "format_confirmation": {"scope": False, "framing": False}, "generation_status": "pending",
                    "auto_regroup_parent_id": parent_id})
            plans.append({"parent_group_id": parent_id, "retained": retained, "children": converted,
                "original_group": deepcopy(parent)})
        return plans

    async def regroup(self):
        samples, passed = self.candidates()
        if not samples:
            return
        self.state["regroup_attempted"] = True
        self.state["auto_start_count"] = self.call_count
        self.persist()
        regroup_record = self.state.setdefault("regroup_attempts", {"attempts": []})
        try:
            value = await self.call({"samples": samples, "max_groups": 5},
                self.legacy.HEADER_DISCOVERY_INSTRUCTIONS + REGROUP_GUIDANCE,
                self.legacy.DiscoveryOutput, "regrouping")
            proposed = value.model_dump(mode="json")
            self.state["regroup_proposal"] = proposed
            plans = self.make_partition(proposed, samples, passed)
            self.record(regroup_record, None, "discovery", None, False)
        except ParserVersionError as exc:
            if exc.code == "parser_workbench_context_limit":
                self.state["decisions"].append({"reason": "context_budget"})
                self.persist()
                return
            if exc.code not in {"parser_groups_invalid", "parser_group_membership_invalid", "parser_group_partition_required"}:
                raise
            self.state["decisions"].append({"reason": "invalid_regroup_proposal"})
            self.persist()
            return
        except Exception as exc:
            error = output_error(exc, "discovery", self.legacy.DiscoveryOutput)
            self.record(regroup_record, error, "discovery", None, False)
            self.state["decisions"].append({"reason": "regroup_request_failed"})
            self.persist()
            return
        for plan in plans:
            parent_id, retained = plan["parent_group_id"], plan["retained"]
            self.progress["regroup_history"].append(deepcopy(plan))
            if retained:
                parent = {**self.groups[parent_id], "case_ids": retained,
                    "format_confirmation": {"scope": False, "framing": False}}
                self.groups[parent_id] = parent
                parent["generation_status"] = "pending"
                self.state["retained_rechecks"].append(parent_id)
            else:
                self.groups.pop(parent_id, None)
                self.progress["replaced_group_ids"].append(parent_id)
            for child in plan["children"]:
                self.groups[child["group_id"]] = child
                self.state["children"].append(child["group_id"])
            self.state["regrouped_group_count"] += len(plan["children"])
        self.state["phase"] = "children"
        # Save the complete partition and all work queues together. No await or
        # intermediate checkpoint may expose a reduced parent without children.
        self.persist()

    async def run(self):
        if self.state["phase"] == "initial":
            for identifier, group in self.originals.items():
                if identifier in self.state["initial_done"]:
                    continue
                await self.author(group)
                self.state["initial_done"].append(identifier)
                self.persist()
            self.state["phase"] = "regroup"
            self.persist()
        if self.state["phase"] == "regroup":
            # A model call interrupted after reservation is not silently issued
            # again. Its consumed budget and completed parent drafts survive.
            if not self.automatic_enabled:
                pass
            elif not self.state["regroup_attempted"]:
                await self.regroup()
            elif not self.state.get("children"):
                self.state["decisions"].append({"reason": "regroup_interrupted"})
            self.state["phase"] = "children"
            self.persist()
        if self.state["phase"] == "children":
            for identifier in self.state["retained_rechecks"]:
                if identifier in self.state["retained_rechecks_done"]:
                    continue
                parent = self.groups[identifier]
                self.live("rechecking", parent, [])
                detail = {"attempt": None, "stage": "authoring", "operation": "retained_rule_recheck",
                    "proposal": parent["rule"], "failed_sample_ids": []}
                try:
                    await self.inspect(parent, [self.samples[self.aliases[case_id]] for case_id in parent["case_ids"]], phase="rechecking")
                    parent["generation_status"] = "generated"
                    self.attempts[identifier].update(status="generated", stop_reason="completed")
                    detail["code"] = "ok"
                except WorkbenchOutputError as exc:
                    parent["generation_status"] = "failed"
                    detail.update(code=exc.code, issues=exc.issues,
                        failed_sample_ids=[self.document["case_map"][alias] for alias in exc.failed_sample_ids])
                self.attempts[identifier]["attempts"].append(detail)
                self.state["retained_rechecks_done"].append(identifier)
                self.persist()
            for identifier in self.state["children"]:
                if self.attempts.get(identifier, {}).get("finished"):
                    continue
                await self.author(self.groups[identifier], automatic=True)
                self.attempts[identifier]["finished"] = True
                self.persist()
            self.state["phase"] = "done"
        rows = []
        for group in self.groups.values():
            known = {row["case_id"]: row for row in self.state["authoring_results"].get(group["group_id"], [])}
            rows.extend(known.get(identifier, {"case_id": identifier, "status": "pending"}) for identifier in group["case_ids"])
        self.progress["failed"] = any(group.get("generation_status") != "generated" for group in self.groups.values())
        prepared = sum(group.get("generation_status") == "generated" for group in self.groups.values())
        phase = "completed" if not self.progress["failed"] else "partial" if prepared else "failed"
        self.live(phase, cases=rows)
        return self.progress


async def run(engine, crypto, identifier, owner, profile, key, document, check):
    return await AutoAuthoring(engine, crypto, identifier, owner, profile, key, document, check).run()


def prepare_application(session, state, result, job, crypto):
    """Validate the whole replacement before the enclosing transaction commits."""
    request = common._decrypt(crypto, job.request_ciphertext)
    code_first = request.get("rule_contract_version") in (7, 8, 9)
    match_semantics = request.get("rule_contract_version") in (8, 9)
    match_repair = request.get("rule_contract_version") == 9
    code_first_policy = CODE_FIRST_POLICY_V2 if match_repair else CODE_FIRST_POLICY
    automatic_enabled = not code_first or request.get("auto_regroup_failed") is True
    automatic_policy = POLICY if automatic_enabled else None
    if (request.get("rule_contract_version") not in (6, 7, 8, 9)
            or code_first and (request.get("code_first_policy") != code_first_policy
                or result.get("code_first_policy") != code_first_policy
                or type(request.get("auto_regroup_failed")) is not bool)
            or match_semantics and (request.get("match_semantics_policy") != MATCH_SEMANTICS_POLICY
                or result.get("match_semantics_policy") != MATCH_SEMANTICS_POLICY)
            or match_repair and (request.get("match_repair_policy") != MATCH_REPAIR_POLICY
                or result.get("match_repair_policy") != MATCH_REPAIR_POLICY)
            or request.get("automatic_regroup_policy") != automatic_policy
            or result.get("automatic_regroup_policy") != automatic_policy
            or result.get("request_hash") != common.digest(request) or state.get("rules_locked")):
        raise ParserVersionError("parser_workbench_frozen_request_mismatch")
    originals = {group["group_id"]: group for group in request["groups"]}
    removed = result.get("replaced_group_ids", [])
    if len(removed) != len(set(removed)) or not set(removed) <= set(originals):
        raise ParserVersionError("parser_group_membership_invalid")
    expected = {identifier for group in originals.values() for identifier in group["case_ids"]}
    members = [identifier for group in result["groups"] for identifier in group["case_ids"]]
    if set(members) != expected or len(members) != len(set(members)):
        raise ParserVersionError("parser_group_partition_required")
    frozen, _ = common.documents(session, crypto)
    all_groups = {group["group_id"]: deepcopy(group) for group in state.get("groups", [])
                  if group["group_id"] not in removed}
    for group in result["groups"]:
        if group["group_id"] not in originals and group["group_id"] in all_groups:
            raise ParserVersionError("parser_groups_invalid")
        all_groups[group["group_id"]] = group
    service.validate_groups(list(all_groups.values()), frozen["cases"], state.get("unclassified_case_ids", []))
    history = result.get("regroup_history") or []
    grouped = {group["group_id"]: group for group in result["groups"]}
    if not automatic_enabled and (history or removed or set(grouped) != set(originals)
            or any(group["case_ids"] != originals[identifier]["case_ids"] for identifier, group in grouped.items())
            or result["_auto_state"].get("regroup_attempted")):
        raise ParserVersionError("parser_group_partition_required")
    lineage_ids = set()
    if sum(len(plan["children"]) for plan in history) > POLICY["max_new_groups"]:
        raise ParserVersionError("parser_groups_invalid")
    for plan in history:
        parent = plan["parent_group_id"]
        if parent not in originals or parent in lineage_ids:
            raise ParserVersionError("parser_group_membership_invalid")
        lineage_ids.add(parent)
        pieces = plan["retained"] + [identifier for child in plan["children"] for identifier in child["case_ids"]]
        if len(pieces) != len(set(pieces)) or set(pieces) != set(originals[parent]["case_ids"]):
            raise ParserVersionError("parser_group_partition_required")
        if plan["retained"] and (grouped[parent]["case_ids"] != plan["retained"]
                or grouped[parent]["format_confirmation"] != {"scope": False, "framing": False}):
            raise ParserVersionError("parser_group_membership_invalid")
        if not plan["retained"] and originals[parent].get("target_rule_id"):
            raise ParserVersionError("parser_rule_revision_conflict")
        for child in plan["children"]:
            actual = grouped.get(child["group_id"])
            expected_rule_id = str(uuid.uuid5(uuid.UUID(session.id), child["group_id"]))
            if (not actual or child["group_id"] in originals or actual.get("target_rule_id")
                    or actual.get("rule_id") != expected_rule_id
                    or actual.get("format_confirmation") != {"scope": False, "framing": False}
                    or actual.get("auto_regroup_parent_id") != parent):
                raise ParserVersionError("parser_group_membership_invalid")
    if set(removed) != {plan["parent_group_id"] for plan in history if not plan["retained"]}:
        raise ParserVersionError("parser_group_membership_invalid")
    for group in result["groups"]:
        if group.get("generation_status") != "generated":
            continue
        if match_semantics:
            try:
                validate_match_conditions(group["rule"])
            except WorkbenchOutputError:
                raise ParserVersionError("parser_workbench_frozen_request_mismatch") from None
        records = result["_auto_state"]["authoring_results"].get(group["group_id"], [])
        if (len(records) != len(group["case_ids"]) or {record["case_id"] for record in records} != set(group["case_ids"])
                or any(record["status"] != "passed" or record["source_valid"] is not True for record in records)
                or result["_auto_state"]["authoring_result_hashes"].get(group["group_id"]) != common.digest(group["rule"])):
            raise ParserVersionError("parser_workbench_frozen_request_mismatch")
    if automatic_enabled:
        state["automatic_regrouping"] = {"schema_version": POLICY["version"], "job_id": job.id,
            "round_count": int(result["_auto_state"]["regroup_attempted"]),
            "lineage": [{"parent_group_id": plan["parent_group_id"],
                "child_group_ids": [child["group_id"] for child in plan["children"]],
                "retained_count": len(plan["retained"]),
                "moved_count": sum(len(child["case_ids"]) for child in plan["children"])} for plan in history],
            "stops": [{"group_id": decision.get("parent_group_id"), "code": decision["reason"]}
                      for decision in result["_auto_state"]["decisions"]]}
    if not history:
        return
    old_confirmation = {key: state.get(key) for key in (
        "groups_confirmed", "groups_confirmed_by", "groups_confirmed_at", "groups_confirmation_source")}
    state.setdefault("format_revisions", []).append({"groups": deepcopy(state.get("groups", [])),
        "unclassified_case_ids": deepcopy(state.get("unclassified_case_ids", [])),
        "confirmation": old_confirmation, "source": "automatic_regroup", "job_id": job.id})
    state.pop("groups_confirmed_by", None)
    state.pop("groups_confirmed_at", None)
    state["groups_confirmation_source"] = "automatic_regroup"
    state["groups_confirmed"] = True
