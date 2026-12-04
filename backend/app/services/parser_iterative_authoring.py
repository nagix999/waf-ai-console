"""Contract 10: bounded vendor pools, frozen successes and local regression.

No held-out inputs, expected values or verdicts enter this module. Existing
scope/framing confirmations are never manufactured by authoring checks.
"""
import asyncio
from copy import deepcopy
import uuid

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ParserWorkbenchJob
from ..parser_rule_schemas import MAX_RULES
from ..parser_rule_schemas_v3 import RuleProposalV3
from . import parser_workbench as common, parser_workbench_v2 as service
from .parser_auto_authoring import AutoAuthoring, _STRUCTURAL_FAILURES, case_result, qualified
from .parser_authoring_preanalysis import authoring_preanalysis
from .parser_authoring_repair import MATCH_REPAIR_INSTRUCTIONS, MATCH_REPAIR_POLICY
from .parser_authoring_semantics import MATCH_CONTRADICTION_CODE, validate_match_conditions
from .parser_http_drafts_v2 import CODE_FIRST_POLICY
from .parser_iterative_contract import POLICY, RULE_INSTRUCTIONS, REGROUP_INSTRUCTIONS, REGEX_REPAIR_INSTRUCTIONS, PROGRESS_VERSION, call_limit, policies
from .parser_jobs import safe_failure
from .parser_rule_engine_v4 import inspect_rule, validate_bundle
from .parser_versions import ParserVersionError
from .parser_workbench_diagnostics import WorkbenchOutputError, output_error
from .parser_engine import valid_source_spans


def _signature(parsed):
    return common.digest({**{key: parsed.get(key) for key in (
        "request_line", "method", "uri", "query", "protocol", "headers", "body", "warnings",
        "raw_source_spans", "raw_query_parameter_names")}, "normalization": parsed.get("normalization")})


def _core(parsed):
    return common.digest({key: parsed.get(key) for key in (
        "request_line", "method", "uri", "query", "protocol", "headers", "body", "raw_source_spans", "raw_query_parameter_names")})


class IterativeAuthoring(AutoAuthoring):
    def __init__(self, engine, crypto, identifier, owner, profile, key, document, check):
        from . import parser_workbench_jobs as worker, parser_workbench_jobs_v2 as jobs
        self.worker, self.legacy = worker, jobs
        self.engine, self.crypto, self.identifier, self.owner = engine, crypto, identifier, owner
        self.profile, self.key, self.document, self.check = profile, key, document, check
        self.code_first = self.match_semantics = self.match_repair = True
        self.code_first_policy = CODE_FIRST_POLICY
        self.automatic_enabled = document["auto_regroup_failed"]
        self.automatic_policy = None
        self.proposal_source, self.attempt, self.wire_details = "code", None, {}
        self.aliases = {value: alias for alias, value in document["case_map"].items()}
        self.samples = {sample["case_id"]: sample for sample in document["samples"]}
        self.originals = {group["group_id"]: deepcopy(group) for group in document["groups"]}
        self.fixed = {group["group_id"]: deepcopy(group) for group in document["retained_groups"]}
        self.initial_limit = len(self.originals) + 2
        self.progress = {"schema_version": "parser-workbench-result-v2", "kind": "rule_generation",
            "request_hash": common.digest(document), **policies(),
            "iterative_authoring_policy": deepcopy(POLICY) if self.automatic_enabled else None,
            "automatic_regroup_policy": None, "groups": [], "group_attempts": [],
            "unclassified_case_ids": list(document.get("unclassified_case_ids", [])),
            "failed": False, "replaced_group_ids": [], "regroup_history": [],
            "_auto_state": {"phase": "bootstrap", "initial_done": [], "initial_repairs": 0,
                "auto_repairs": 0, "authoring_results": {}, "authoring_result_hashes": {},
                "regrouped_group_count": 0, "accepted_groups": [], "retained_rows": {},
                "inspection_cache": {}, "fallback": {}, "regression_hashes": {},
                "regression_failures": {}, "round": 0, "round_queue": [], "round_done": [],
                "retained_queue": [], "retained_done": [], "partition_signatures": [],
                "regroup_attempted": False, "decisions": [], "stop_reason": None}}
        with Session(engine) as db:
            job = db.scalar(select(ParserWorkbenchJob).where(*worker._owned(identifier, owner)))
            if (job is None or job.workbench_id != document["workbench_id"]
                    or job.metadata_json.get("call_limit") != call_limit(len(self.originals), self.automatic_enabled)):
                raise ParserVersionError("parser_workbench_frozen_request_mismatch")
            self.call_count, self.call_limit = job.metadata_json.get("call_count", 0), job.metadata_json["call_limit"]
            workbench = common.get_session(db, job.workbench_id)
            self.baseline = service.get_version(db, workbench.baseline_version_id)
            self.baseline_bundle = service._reader()(self.baseline, crypto) or {"rules": []}
            previous = common._decrypt(crypto, job.result_ciphertext) if job.result_ciphertext else None
        if previous is not None:
            for key in ("request_hash", "schema_version", "kind", *policies(), "iterative_authoring_policy"):
                if previous.get(key) != self.progress.get(key):
                    raise ParserVersionError("parser_workbench_frozen_request_mismatch")
            self.progress = previous
        self.state = self.progress["_auto_state"]
        if (self.state.get("phase") not in {"bootstrap", "initial", "plan", "retained", "children", "round_end", "done"}
                or type(self.state.get("round")) is not int or not 0 <= self.state["round"] <= 2
                or any(type(self.state.get(key)) is not int or not 0 <= self.state[key] <= 2
                       for key in ("initial_repairs", "auto_repairs"))):
            raise ParserVersionError("parser_workbench_frozen_request_mismatch")
        self.groups = {group["group_id"]: group for group in self.progress["groups"]} if previous else deepcopy(self.originals)
        members = [case for group in self.groups.values() for case in group["case_ids"]]
        known = {case for group in self.originals.values() for case in group["case_ids"]}
        if len(members) != len(set(members)) or set(members) != known:
            raise ParserVersionError("parser_group_partition_required")
        self.attempts = {record["group_id"]: record for record in self.progress["group_attempts"]}

    def persist(self):
        self._global()
        if isinstance(self.progress.get("live_progress"), dict):
            self.progress["live_progress"]["global_progress"] = deepcopy(self.progress["global_progress"])
        super().persist()

    def _global(self):
        rows = dict(self.state.get("retained_rows", {}))
        accepted = set(self.state.get("accepted_groups", []))
        for group in self.groups.values():
            current = {row["case_id"]: row for row in self.state["authoring_results"].get(group["group_id"], [])}
            conflicts = set(self.state.get("regression_failures", {}).get(group["group_id"], []))
            for identifier in group["case_ids"]:
                row = deepcopy(current.get(identifier, {"case_id": identifier, "status": "pending"}))
                if group["group_id"] not in accepted and row["status"] == "passed":
                    row.update(status="pending", code="parser_group_not_qualified")
                if identifier in conflicts:
                    row.update(status="failed", code="parser_bundle_regression_failed")
                rows[identifier] = row
        ordered = [rows.get(identifier, {"case_id": identifier, "status": "pending"}) for identifier in self.aliases]
        passed = sum(row["status"] == "passed" for row in ordered)
        failed = sum(row["status"] == "failed" for row in ordered)
        self.progress["global_progress"] = {"schema_version": PROGRESS_VERSION, "scope": "authoring",
            "total": len(ordered), "target_total": sum(len(group["case_ids"]) for group in self.originals.values()),
            "passed": passed, "failed": failed, "unchecked": len(ordered) - passed - failed,
            "remaining": len(ordered) - passed, "round": self.state["round"],
            "max_rounds": 2 if self.automatic_enabled else 0,
            "call_count": self.call_count, "call_limit": self.call_limit,
            "stop_reason": self.state.get("stop_reason"), "cases": ordered}

    def completed(self, identifier):
        return (super().completed(identifier) and self.state["regression_hashes"].get(identifier)
                == common.digest(self.groups[identifier]["rule"]))

    def _rules(self, groups):
        prepared = [group for group in groups if group.get("rule")]
        if not prepared:
            return deepcopy(self.baseline_bundle.get("rules", []))
        return service.candidate_bundle({"groups": prepared, "selected_group_ids": None}, self.baseline, self.crypto)["rules"]

    def _summary(self, sample, rule):
        key = common.digest(rule)
        cache = self.state["inspection_cache"].setdefault(key, {})
        identifier = self.document["case_map"][sample["case_id"]]
        if identifier not in cache:
            diagnostic = inspect_rule(sample["raw_payload"], rule, waf_vendor=sample["waf_vendor"])
            valid = qualified(diagnostic)
            signature = None
            if valid:
                from . import parser_rule_engine as reader
                from . import parser_rule_engine_v3 as historical
                from .parser_rule_engine_v4 import _framed
                context = reader._Context(sample["raw_payload"], reader._Budget())
                extracted = reader._extract(rule["definition"]["extract"], context)
                extracted, excluded = _framed(extracted, rule["definition"], context.budget)
                parsed, quality = historical._recognize(sample["raw_payload"], extracted, rule, excluded)
                valid = bool(quality)
                if valid:
                    signature = common.digest(historical._interpretation_key(parsed, extracted))
            cache[identifier] = {"qualified": valid, "signature": signature,
                "core": _core(parsed) if valid else None, "meaningful": bool(valid and parsed.get("method") and parsed.get("uri"))}
        return cache[identifier]

    def _select(self, sample, rules):
        summaries = [row for rule in rules
            if rule["waf_vendor"].strip().casefold() == sample["waf_vendor"].strip().casefold()
            and (row := self._summary(sample, rule))["qualified"]]
        signatures = {row["signature"] for row in summaries}
        identifier = self.document["case_map"][sample["case_id"]]
        if len(signatures) == 1:
            return {"signature": next(iter(signatures)), "core": summaries[0]["core"],
                "meaningful": summaries[0]["meaningful"], "ambiguous": False, "valid": True}
        fallback = self.state["fallback"][identifier]
        return {**fallback, "ambiguous": len(signatures) > 1}

    def _regress_sync(self, group):
        accepted = [self.groups[identifier] for identifier in self.state["accepted_groups"] if identifier != group["group_id"]]
        fixed = [value for value in self.fixed.values() if value.get("rule") and value.get("generation_status") != "failed"]
        before_rules, after_rules = self._rules(fixed + accepted), self._rules(fixed + accepted + [group])
        candidate = service._bundle([group])["rules"][0]
        own, failures = set(group["case_ids"]), []
        protected = {value for identifier in self.state["accepted_groups"] for value in self.groups[identifier]["case_ids"]}
        protected.update(value for value, row in self.state["retained_rows"].items() if row["status"] == "passed")
        for sample in self.samples.values():
            identifier = self.document["case_map"][sample["case_id"]]
            after = self._select(sample, after_rules)
            if identifier in own:
                expected = self._summary(sample, candidate)
                valid = expected["qualified"] and after["valid"] and not after["ambiguous"] and after["signature"] == expected["signature"]
            else:
                before = self._select(sample, before_rules)
                # Pending inputs are not previously verified successes. A
                # declared body/partial correction may legitimately improve a
                # generic fallback; it earns no global pass until its own
                # group is qualified. Existing successes stay strictly fixed.
                valid = after == before if identifier in protected else not after["ambiguous"] or after == before
                excluded = identifier in self.document.get("unclassified_case_ids", []) or any(
                    identifier in value["case_ids"] and value["group_id"] not in (self.document.get("validation_selected_group_ids") or [])
                    for value in self.fixed.values()) if self.document.get("validation_selected_group_ids") is not None else identifier in self.document.get("unclassified_case_ids", [])
                if excluded and self._summary(sample, candidate)["qualified"]:
                    valid = False
            if not valid:
                failures.append(identifier)
        return failures

    async def inspect(self, group, samples, *, phase="checking"):
        await super().inspect(group, samples, phase=phase)
        self.check()
        failures = await asyncio.to_thread(self._regress_sync, group)
        self.check()
        self.state["regression_failures"][group["group_id"]] = failures
        if failures:
            raise WorkbenchOutputError("parser_workbench_authoring_failed", "authoring", previous_rule=group["rule"],
                failed_sample_ids=[self.aliases[value] for value in failures[:8]],
                issues=[{"field": "match", "type": "parser_bundle_regression_failed"}])
        self.state["regression_hashes"][group["group_id"]] = common.digest(group["rule"])
        self.persist()

    async def bootstrap(self):
        self.live("checking", cases=[{"case_id": identifier, "status": "pending"} for identifier in self.aliases])
        for sample in self.samples.values():
            identifier = self.document["case_map"][sample["case_id"]]
            if identifier not in self.state["fallback"]:
                parsed = service.parse_version_payload(sample["raw_payload"], self.baseline, self.crypto, waf_vendor=sample["waf_vendor"])
                self.state["fallback"][identifier] = {"signature": _signature(parsed), "core": _core(parsed),
                    "meaningful": bool(parsed.get("method") and parsed.get("uri")), "valid": valid_source_spans(sample["raw_payload"], parsed)}
            self.check()
            await asyncio.sleep(0)
        fixed_rules = self._rules([group for group in self.fixed.values() if group.get("rule") and group.get("generation_status") != "failed"])
        for group in self.fixed.values():
            if not group.get("rule") or group.get("generation_status") == "failed":
                continue
            rule = service._bundle([group])["rules"][0]
            rows, all_valid = [], True
            for identifier in group["case_ids"]:
                sample = self.samples[self.aliases[identifier]]
                diagnostic = inspect_rule(sample["raw_payload"], rule, waf_vendor=sample["waf_vendor"])
                row = case_result(sample, diagnostic, self.document["case_map"])
                selected = self._select(sample, fixed_rules)
                own = self._summary(sample, rule)
                valid = row["status"] == "passed" and not selected["ambiguous"] and selected["signature"] == own["signature"]
                if not valid:
                    all_valid = False
                    if row["status"] == "passed":
                        row.update(status="failed", code="parser_bundle_regression_failed")
                rows.append(row)
            for row in rows:
                if not all_valid and row["status"] == "passed":
                    row.update(status="pending", code="parser_group_not_qualified")
                self.state["retained_rows"][row["case_id"]] = row
        self.state["phase"] = "initial"
        self.persist()

    async def author(self, group, *, automatic=False):
        identifier = group["group_id"]
        if self.completed(identifier):
            return
        group = deepcopy(group)
        record = self.attempts.setdefault(identifier, {"group_id": identifier, "status": "failed", "calls": [], "attempts": []})
        samples = [self.samples[self.aliases[value]] for value in group["case_ids"]]
        if await self.code_draft(group, samples, record):
            return
        inputs = {"group": self.legacy._wire_group(group, self.aliases), "samples": samples}
        observations = await asyncio.to_thread(authoring_preanalysis, samples)
        self.check()
        if observations:
            inputs["format_observations"] = observations
        while True:
            pending = record.get("_provider_output")
            completed_calls = {entry.get("attempt") for entry in record["attempts"] if entry.get("attempt") is not None}
            if not pending and record["calls"] and record["calls"][-1] not in completed_calls:
                self.proposal_source = "model"
                record.update(stop_reason="remote_interrupted", status="failed")
                self.groups[identifier]["generation_status"] = "failed"
                self.persist()
                return
            correction = bool(record["calls"])
            pending_repair = correction and record.get("_repair_pending_for_call") == record["calls"][-1]
            repair_key = "auto_repairs" if automatic else "initial_repairs"
            phase_limit = min(self.call_limit, self.state.get("auto_start_count", self.initial_limit) + 8) if automatic else self.initial_limit
            if not pending and (self.call_count >= phase_limit or correction and not pending_repair and self.state[repair_key] >= 2):
                record["stop_reason"] = "call_limit" if self.call_count >= phase_limit else "shared_repair_budget_exhausted"
                break
            saved = record.get("_feedback")
            feedback = WorkbenchOutputError(**saved) if correction and saved else None
            self.attempt, self.wire_details, stage, proposal, model_repair = None, {}, "response", None, None
            try:
                if pending:
                    if (pending.get("output_hash") != common.digest(pending.get("output"))
                            or pending.get("checkpoint_hash") != common.digest({key: value for key, value in pending.items() if key != "checkpoint_hash"})
                            or pending.get("attempt") != record["calls"][-1]):
                        raise ParserVersionError("parser_workbench_frozen_request_mismatch")
                    self.attempt, self.wire_details = pending["attempt"], pending.get("wire_details", {})
                    correction = pending.get("correction", correction)
                    value = RuleProposalV3.model_validate(pending["output"])
                    repair = pending.get("repair")
                else:
                    if correction and not pending_repair:
                        self.state[repair_key] += 1
                        record["_repair_pending_for_call"] = record["calls"][-1]
                        self.persist()
                    call_inputs, instructions, repair = inputs, RULE_INSTRUCTIONS, None
                    if feedback and feedback.code == MATCH_CONTRADICTION_CODE and feedback.previous_rule:
                        repair = await self.repair_plan(group, samples, record, feedback.previous_rule)
                        call_inputs = {**inputs, "match_repair": repair}
                        instructions = REGEX_REPAIR_INSTRUCTIONS
                    elif feedback and any(issue.get("type") == "parser_bundle_regression_failed" for issue in feedback.issues):
                        call_inputs = {**inputs, "protected_samples": [self.samples[alias] for alias in feedback.failed_sample_ids
                            if alias in self.samples and alias not in {sample["case_id"] for sample in samples}][:8]}
                    value = await self.call(call_inputs, instructions, RuleProposalV3,
                        "correcting" if correction else "regenerating" if automatic else "generating", group, feedback, record)
                    output = value.model_dump(mode="json")
                    record["_provider_output"] = {"attempt": self.attempt, "output": output,
                        "output_hash": common.digest(output), "wire_details": deepcopy(self.wire_details), "repair": repair,
                        "correction": correction}
                    record["_provider_output"]["checkpoint_hash"] = common.digest(record["_provider_output"])
                    self.persist()
                proposal = value.model_dump(mode="json")
                if repair:
                    model_repair = {"model_proposal": deepcopy(proposal), "server_preserved_fields": list(repair["preserved_fields"])}
                    proposal.update(deepcopy(repair["preserved_fields"]))
                stage = "rule_validation"
                validate_match_conditions(proposal)
                candidate = {**group, "rule": proposal, "content_scope": proposal["content_scope"],
                    "framing": proposal["framing"], "proposal_source": "model"}
                flags = dict(group.get("format_confirmation") or {"scope": False, "framing": False})
                for field, name in (("content_scope", "scope"), ("framing", "framing")):
                    if group.get(field) != candidate[field]:
                        flags[name] = False
                candidate["format_confirmation"] = flags
                validate_bundle(service._bundle([candidate], validate=False))
                self.groups[identifier] = candidate
                stage = "authoring"
                await self.inspect(candidate, samples)
                record.update(status="generated", stop_reason="completed", proposal_source="model")
                candidate["generation_status"] = "generated"
                self.record(record, None, stage, group, correction, proposal)
                if model_repair:
                    record["attempts"][-1].update(model_repair)
                record.pop("_provider_output", None)
                self.persist()
                return
            except ParserVersionError as exc:
                if exc.code != "parser_workbench_context_limit":
                    raise
                record.update(stop_reason="nonrepairable", status="failed")
                record["attempts"].append({"attempt": None, "stage": "input_budget", "operation": "model_input_budget",
                    "code": exc.code, "failed_sample_ids": []})
                self.state["decisions"].append({"round": self.state["round"], "group_id": identifier, "code": "context_budget"})
                break
            except Exception as exc:
                error = WorkbenchOutputError(safe_failure(exc), "transport") if isinstance(exc, (httpx.HTTPError, TimeoutError)) else output_error(exc, stage, RuleProposalV3, proposal)
                self.record(record, error, stage, group, correction, proposal)
                if model_repair and self.attempt is not None:
                    record["attempts"][-1].update(model_repair)
                record.pop("_provider_output", None)
                self.groups[identifier]["generation_status"] = "failed"
                self.persist()
                if not isinstance(exc, ValueError) or error.stage == "transport" or error.code == "parser_workbench_refusal":
                    record["stop_reason"] = "nonrepairable"
                    break
        self.groups[identifier]["generation_status"] = "failed"
        self.persist()

    def accept(self, identifier):
        if self.completed(identifier) and identifier not in self.state["accepted_groups"]:
            self.state["accepted_groups"].append(identifier)
            self.state.setdefault("success_snapshots", {})[identifier] = common.digest(self.groups[identifier])
            self.state.setdefault("success_rounds", {})[identifier] = self.state["round"]
            self.state["regression_failures"].pop(identifier, None)
        self.persist()

    def eligible(self):
        samples, parents = [], {}
        for identifier, group in self.groups.items():
            record = self.attempts.get(identifier, {})
            rows = self.state["authoring_results"].get(identifier, [])
            last = (record.get("attempts") or [{}])[-1]
            if (identifier in self.state["accepted_groups"] or not group.get("rule") or not rows
                    or record.get("stop_reason") in {"nonrepairable", "remote_interrupted"}
                    or last.get("stage") != "authoring"
                    or any(issue.get("type") == "parser_bundle_regression_failed" for issue in last.get("issues", []))
                    or self.state["authoring_result_hashes"].get(identifier) != common.digest(group["rule"])):
                continue
            failed = [row for row in rows if row["status"] == "failed"]
            if not failed or any(row["code"] not in _STRUCTURAL_FAILURES for row in failed):
                continue
            if group.get("target_rule_id") and len(failed) == len(group["case_ids"]):
                self.state["decisions"].append({"round": self.state["round"], "group_id": identifier, "code": "replacement_requires_review"})
                continue
            parents[identifier] = group
            samples.extend({**self.samples[self.aliases[row["case_id"]]], "previous_group_id": identifier} for row in failed)
        return samples, parents

    def partition(self, proposal, samples, parents):
        checked = service.validate_groups(proposal["groups"], [{**sample, "role": "authoring"} for sample in samples], proposal["unclassified_case_ids"])
        if len(checked) > 5:
            raise ParserVersionError("parser_groups_invalid")
        sample_map = {sample["case_id"]: sample for sample in samples}
        children, moved = [], set()
        for value in checked:
            members = {self.document["case_map"][alias] for alias in value["case_ids"]}
            sources = sorted({sample_map[alias]["previous_group_id"] for alias in value["case_ids"]})
            ordered = [identifier for identifier in self.aliases if identifier in members]
            gid = "iter_" + uuid.uuid5(uuid.NAMESPACE_URL, self.identifier + str(self.state["round"]) + common.digest(ordered)).hex[:24]
            children.append({**value, "group_id": gid, "case_ids": ordered,
                "waf_vendor": sample_map[value["case_ids"][0]]["waf_vendor"],
                "rule_id": str(uuid.uuid5(uuid.UUID(self.document["workbench_id"]), gid)), "rule_version": 1,
                "format_confirmation": {"scope": False, "framing": False}, "generation_status": "pending",
                "origin_group_ids": sources})
            moved.update(members)
        result, retained, changed = deepcopy(self.groups), [], []
        for identifier, parent in parents.items():
            remaining = [value for value in parent["case_ids"] if value not in moved]
            if len(remaining) == len(parent["case_ids"]):
                continue
            if not remaining and parent.get("target_rule_id"):
                raise ParserVersionError("parser_rule_revision_conflict")
            changed.append(identifier)
            if remaining:
                result[identifier] = {**deepcopy(parent), "case_ids": remaining,
                    "format_confirmation": {"scope": False, "framing": False}, "generation_status": "pending"}
                retained.append(identifier)
            else:
                result.pop(identifier)
        result.update({value["group_id"]: value for value in children})
        if len(result) + len(self.fixed) > common.MAX_GROUPS:
            raise ParserVersionError("parser_groups_limit")
        active_rule_ids = {rule["rule_id"] for rule in self.baseline_bundle.get("rules", [])}
        active_rule_ids.update(value.get("rule_id", value["group_id"]) for value in [*self.fixed.values(), *result.values()])
        if len(active_rule_ids) > MAX_RULES:
            raise ParserVersionError("parser_rule_count_limit")
        signature = common.digest(sorted(sorted(value["case_ids"]) for value in result.values()))
        current = common.digest(sorted(sorted(value["case_ids"]) for value in self.groups.values()))
        if signature == current or signature in self.state["partition_signatures"]:
            return None
        # Only block a value-only split when code proves the same HTTP source
        # position/layout and declared scope on both pieces. Unsupported text
        # and body-only formats do not acquire guessed structure here.
        from .parser_http_drafts_v2 import _common_structure
        proofs = {}
        new_ids = {piece["group_id"] for piece in children}
        pieces = [*children, *[result[identifier] for identifier in retained]]
        for piece in pieces:
            if piece.get("content_scope") not in {"http_request", "http_partial"}:
                continue
            observations = _common_structure([self.samples[self.aliases[value]] for value in piece["case_ids"]], piece)
            if observations is not None:
                proof = (piece["waf_vendor"].strip().casefold(), piece["content_scope"], *observations)
                is_new = piece["group_id"] in new_ids
                if proof in proofs and (is_new or proofs[proof]):
                    return None
                proofs[proof] = proofs.get(proof, False) or is_new
        return result, retained, children, {"round": self.state["round"], "parent_group_ids": changed,
            "parents": {identifier: deepcopy(parents[identifier]) for identifier in changed},
            "retained": [{"group_id": identifier, "case_ids": result[identifier]["case_ids"]} for identifier in retained],
            "children": deepcopy(children), "moved_count": len(moved), "signature": signature,
            "frozen_success_ids": list(self.state["accepted_groups"])}

    async def plan(self):
        samples, parents = self.eligible()
        pending = self.state.get("regroup_job")
        if not samples:
            self.stop("remote_interrupted" if any(record.get("stop_reason") == "remote_interrupted" for record in self.attempts.values()) else "no_structural_failures")
            return
        if pending is None and self.state["round"] >= 2:
            self.stop("round_limit")
            return
        if pending is None and self.call_count >= self.call_limit:
            self.stop("call_limit")
            return
        if pending is None:
            self.state["round"] += 1
            self.state["auto_repairs"] = 0
            self.state["auto_start_count"] = self.call_count
            self._global()
            self.state["round_start_passed"] = self.progress["global_progress"]["passed"]
            pending = {"round": self.state["round"], "calls_before": self.call_count, "proposal": None,
                "samples_hash": common.digest(samples)}
            self.state["regroup_job"] = pending
            self.persist()
        if (pending.get("round") != self.state["round"] or pending.get("samples_hash") != common.digest(samples)
                or type(pending.get("calls_before")) is not int or not 0 <= pending["calls_before"] <= self.call_count):
            raise ParserVersionError("parser_workbench_frozen_request_mismatch")
        if pending["proposal"] is None and self.call_count != pending["calls_before"]:
            self.stop("remote_interrupted")
            return
        record = self.state.setdefault("regroup_attempts", {"attempts": []})
        try:
            if pending["proposal"] is None:
                self.attempt = None
                value = await self.call({"samples": samples, "max_groups": 5}, REGROUP_INSTRUCTIONS,
                    self.legacy.DiscoveryOutput, "regrouping")
                pending.update(proposal=value.model_dump(mode="json"), attempt=self.attempt,
                    proposal_hash=common.digest(value.model_dump(mode="json")), wire_details=deepcopy(self.wire_details))
                self.persist()
            if pending.get("proposal_hash") != common.digest(pending["proposal"]):
                raise ParserVersionError("parser_workbench_frozen_request_mismatch")
            self.attempt, self.wire_details = pending["attempt"], pending.get("wire_details", {})
            planned = self.partition(pending["proposal"], samples, parents)
            self.record(record, None, "discovery", None, False)
            if planned is None:
                self.stop("same_partition")
                return
        except ParserVersionError as exc:
            codes = {"parser_workbench_context_limit": "context_budget", "parser_groups_limit": "group_limit",
                "parser_rule_count_limit": "rule_limit", "parser_rule_revision_conflict": "replacement_requires_review",
                "parser_groups_invalid": "invalid_partition", "parser_group_membership_invalid": "invalid_partition",
                "parser_group_partition_required": "invalid_partition"}
            if exc.code not in codes:
                raise
            self.stop(codes[exc.code])
            return
        except Exception as exc:
            self.record(record, output_error(exc, "discovery", self.legacy.DiscoveryOutput), "discovery", None, False)
            self.stop("regroup_failed")
            return
        self.groups, retained, children, history = planned
        self.progress["regroup_history"].append(history)
        self.progress["replaced_group_ids"] = sorted(set(self.originals) - set(self.groups))
        self.state["partition_signatures"].append(history["signature"])
        self.state["round_queue"] = [value["group_id"] for value in children]
        self.state["round_done"], self.state["retained_queue"], self.state["retained_done"] = [], retained, []
        self.state["regrouped_group_count"] += len(children)
        self.state["regroup_attempted"] = True
        self.state["phase"] = "retained"
        self.persist()

    def stop(self, code):
        self.state["stop_reason"], self.state["phase"] = code, "done"
        self.state["decisions"].append({"round": self.state["round"], "code": code})
        self.persist()

    async def run(self):
        if self.state["phase"] == "bootstrap":
            await self.bootstrap()
        if self.state["phase"] == "initial":
            for identifier in self.originals:
                if identifier in self.state["initial_done"]:
                    continue
                await self.author(self.groups[identifier])
                self.accept(identifier)
                self.state["initial_done"].append(identifier)
                self.persist()
            self.state["phase"] = "plan"
            self.persist()
        while self.state["phase"] != "done":
            if self.state["phase"] == "plan":
                if not self.automatic_enabled:
                    self.stop("remote_interrupted" if any(record.get("stop_reason") == "remote_interrupted" for record in self.attempts.values()) else "automatic_disabled")
                    break
                await self.plan()
            if self.state["phase"] == "retained":
                for identifier in self.state["retained_queue"]:
                    if identifier in self.state["retained_done"]:
                        continue
                    group = self.groups[identifier]
                    record = self.attempts[identifier]
                    detail = {"attempt": None, "stage": "authoring", "operation": "retained_rule_recheck", "proposal": group["rule"], "failed_sample_ids": []}
                    try:
                        await self.inspect(group, [self.samples[self.aliases[value]] for value in group["case_ids"]], phase="rechecking")
                        group["generation_status"] = "generated"
                        record.update(status="generated", stop_reason="completed")
                        detail["code"] = "ok"
                        record["attempts"].append(detail)
                        self.accept(identifier)
                    except WorkbenchOutputError as exc:
                        group["generation_status"] = "failed"
                        record.update(status="failed", stop_reason="nonrepairable")
                        detail.update(code=exc.code, issues=exc.issues)
                        record["attempts"].append(detail)
                    self.state["retained_done"].append(identifier)
                    self.persist()
                self.state["phase"] = "children"
                self.persist()
            if self.state["phase"] == "children":
                for identifier in self.state["round_queue"]:
                    if identifier in self.state["round_done"]:
                        continue
                    await self.author(self.groups[identifier], automatic=True)
                    self.accept(identifier)
                    self.state["round_done"].append(identifier)
                    self.persist()
                self.state["phase"] = "round_end"
                self.persist()
            if self.state["phase"] == "round_end":
                self._global()
                if self.progress["global_progress"]["passed"] <= self.state["round_start_passed"]:
                    self.stop("no_improvement")
                else:
                    self.state["regroup_job"] = None
                    self.state["phase"] = "plan"
                    self.persist()
        self._global()
        self.progress["failed"] = any(group.get("generation_status") != "generated" for group in self.groups.values())
        if not self.progress["failed"]:
            self.state["stop_reason"] = "completed"
        phase = "completed" if not self.progress["failed"] else "partial" if self.state["accepted_groups"] else "failed"
        self.live(phase, cases=[row for group in self.groups.values() for row in self.state["authoring_results"].get(group["group_id"], [])])
        return self.progress


async def run(engine, crypto, identifier, owner, profile, key, document, check):
    return await IterativeAuthoring(engine, crypto, identifier, owner, profile, key, document, check).run()


def prepare_application(session, state, result, job, crypto, *, frozen=None):
    from .parser_iterative_contract import validate_request
    request = common._decrypt(crypto, job.request_ciphertext)
    if frozen is None:
        frozen, _ = common.documents(session, crypto)
    validate_request(request, frozen, state, job.kind)
    if (state.get("rules_locked") or request.get("workbench_id") != session.id
            or result.get("request_hash") != common.digest(request) or result.get("kind") != "rule_generation"
            or result.get("iterative_authoring_policy") != request.get("iterative_authoring_policy")
            or any(result.get(key) != value for key, value in policies().items())):
        raise ParserVersionError("parser_workbench_frozen_request_mismatch")
    progress = result.get("_auto_state") or {}
    if progress.get("phase") != "done" or type(progress.get("round")) is not int or not 0 <= progress["round"] <= 2:
        raise ParserVersionError("parser_workbench_frozen_request_mismatch")
    originals = {group["group_id"]: group for group in request["groups"]}
    working = {identifier: list(group["case_ids"]) for identifier, group in originals.items()}
    histories = result.get("regroup_history") or []
    if len(histories) > 2 or histories and request["auto_regroup_failed"] is not True:
        raise ParserVersionError("parser_group_partition_required")
    created = set()
    retained_ids, seen_partitions = set(), set()
    fixed_ids = {group["group_id"] for group in request["retained_groups"]}
    for number, plan in enumerate(histories, 1):
        parents = plan.get("parent_group_ids", [])
        children = plan.get("children", [])
        if (plan.get("round") != number or len(parents) != len(set(parents))
                or not set(parents) <= set(working) or set(parents) & set(plan.get("frozen_success_ids", []))
                or any(progress.get("success_rounds", {}).get(identifier, 99) < number for identifier in parents)
                or not 1 <= len(children) <= 5):
            raise ParserVersionError("parser_group_partition_required")
        for identifier in parents:
            original = plan.get("parents", {}).get(identifier, {})
            if original.get("case_ids") != working[identifier]:
                raise ParserVersionError("parser_group_partition_required")
        parent_members = {case for identifier in parents for case in working[identifier]}
        pieces, replacements = [], {}
        for retained in plan.get("retained", []):
            identifier = retained["group_id"]
            if identifier not in parents or identifier in replacements or not retained["case_ids"]:
                raise ParserVersionError("parser_group_partition_required")
            replacements[identifier] = retained["case_ids"]
            retained_ids.add(identifier)
            pieces.extend(retained["case_ids"])
        for identifier in parents:
            if plan["parents"][identifier].get("target_rule_id") and identifier not in replacements:
                raise ParserVersionError("parser_rule_revision_conflict")
        for child in children:
            identifier = child["group_id"]
            contributed = {parent for parent in parents if set(child["case_ids"]) & set(working[parent])}
            origins = child.get("origin_group_ids", [])
            if (identifier in working or identifier in created or identifier in fixed_ids or child.get("target_rule_id")
                    or len(origins) != len(set(origins)) or set(origins) != contributed
                    or child.get("format_confirmation") != {"scope": False, "framing": False}
                    or child.get("rule_id") != str(uuid.uuid5(uuid.UUID(session.id), identifier))):
                raise ParserVersionError("parser_group_membership_invalid")
            replacements[identifier] = child["case_ids"]
            created.add(identifier)
            pieces.extend(child["case_ids"])
        if len(pieces) != len(set(pieces)) or set(pieces) != parent_members:
            raise ParserVersionError("parser_group_partition_required")
        previous_partition = common.digest(sorted(sorted(members) for members in working.values()))
        for identifier in parents:
            working.pop(identifier)
        working.update(replacements)
        partition = common.digest(sorted(sorted(members) for members in working.values()))
        if partition == previous_partition or partition in seen_partitions or plan.get("signature") != partition:
            raise ParserVersionError("parser_group_partition_required")
        seen_partitions.add(partition)
    actual = {group["group_id"]: group for group in result["groups"]}
    if (len(actual) != len(result["groups"]) or set(actual) != set(working)
            or any(group["case_ids"] != working[identifier] for identifier, group in actual.items())
            or set(result.get("replaced_group_ids", [])) != set(originals) - set(actual)):
        raise ParserVersionError("parser_group_partition_required")
    all_groups = {group["group_id"]: deepcopy(group) for group in state.get("groups", []) if group["group_id"] not in originals}
    all_groups.update(actual)
    service.validate_groups(list(all_groups.values()), frozen["cases"], state.get("unclassified_case_ids", []))
    for identifier, group in actual.items():
        if identifier in created | retained_ids and group.get("format_confirmation") != {"scope": False, "framing": False}:
            raise ParserVersionError("parser_group_membership_invalid")
        if identifier in originals:
            original = originals[identifier]
            if any(group.get(key) != original.get(key) for key in ("target_rule_id", "rule_id", "rule_version")):
                raise ParserVersionError("parser_rule_revision_conflict")
            if (group.get("content_scope") != original.get("content_scope") and group["format_confirmation"].get("scope") is True
                    or group.get("framing") != original.get("framing") and group["format_confirmation"].get("framing") is True):
                raise ParserVersionError("parser_format_confirmation_required")
        if group.get("generation_status") != "generated":
            continue
        rows = progress.get("authoring_results", {}).get(identifier, [])
        if (len(rows) != len(group["case_ids"]) or {row["case_id"] for row in rows} != set(group["case_ids"])
                or any(row["status"] != "passed" or row["source_valid"] is not True for row in rows)
                or progress.get("authoring_result_hashes", {}).get(identifier) != common.digest(group["rule"])
                or progress.get("regression_hashes", {}).get(identifier) != common.digest(group["rule"])
                or progress.get("success_snapshots", {}).get(identifier) != common.digest(group)):
            raise ParserVersionError("parser_workbench_frozen_request_mismatch")
        validate_match_conditions(group["rule"])
    if not set(progress.get("accepted_groups", [])) <= set(actual):
        raise ParserVersionError("parser_workbench_frozen_request_mismatch")
    state["iterative_authoring"] = {"schema_version": POLICY["version"], "job_id": job.id,
        "round_count": progress["round"], "lineage": [{"round": plan["round"],
            "parent_group_ids": plan["parent_group_ids"], "child_group_ids": [child["group_id"] for child in plan["children"]],
            "moved_count": plan["moved_count"]} for plan in histories], "stops": progress.get("decisions", [])}
    if histories:
        state.setdefault("format_revisions", []).append({"groups": deepcopy(state.get("groups", [])),
            "unclassified_case_ids": deepcopy(state.get("unclassified_case_ids", [])), "source": "iterative_authoring", "job_id": job.id})
        state.update(groups_confirmation_source="automatic_regroup", groups_confirmed=True, selected_group_ids=None, inspection_cache=None)
        state.pop("groups_confirmed_by", None)
        state.pop("groups_confirmed_at", None)
