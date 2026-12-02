"""Contract 11: narrow provider schemas with frozen contract-10 orchestration.

Only generation changes. The source/recognition checks, vendor pools, call cap,
human approvals and runtime V3 model are reused without editing old artifacts.
"""
from copy import deepcopy
from types import SimpleNamespace

from pydantic import BaseModel, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..models import ParserWorkbenchJob
from ..parser_rule_schemas_v3 import RuleProposalV3
from . import parser_workbench as common
from .parser_generation_schemas import (
    GENERATION_INSTRUCTIONS, GENERATION_SCHEMA_POLICY, MODELS, assemble,
    generation_profile, schema_descriptor,
)
from .parser_iterative_authoring import IterativeAuthoring
from .parser_versions import ParserVersionError
from .parser_workbench_diagnostics import WorkbenchOutputError, output_error


def _mismatch():
    raise ParserVersionError("parser_workbench_frozen_request_mismatch")


def validate_request(document, frozen, state, kind):
    from .parser_iterative_contract import validate_request as previous
    if (type(document.get("rule_contract_version")) is not int or document["rule_contract_version"] != 11
            or document.get("generation_schema_policy") != GENERATION_SCHEMA_POLICY):
        _mismatch()
    adapted = deepcopy(document)
    adapted["rule_contract_version"] = 10
    adapted.pop("generation_schema_policy", None)
    previous(adapted, frozen, state, kind)


def _context(group, samples):
    return common.digest({"group_id": group["group_id"], "case_ids": group["case_ids"],
        "waf_vendor": group["waf_vendor"], "samples": samples})


def _validated_checkpoint(value, group, samples):
    """Bind a received response to its exact source, schema and V3 assembly."""
    if (not isinstance(value, dict)
            or value.get("checkpoint_hash") != common.digest({key: item for key, item in value.items() if key != "checkpoint_hash"})
            or value.get("context_hash") != _context(group, samples)):
        _mismatch()
    descriptor = schema_descriptor(generation_profile(samples))
    if value.get("generation_schema") != descriptor:
        _mismatch()
    try:
        wire = MODELS[descriptor["profile"]].model_validate(value.get("model_proposal"))
        assembled = assemble(wire)
    except (ValueError, TypeError):
        _mismatch()
    if value.get("assembled_proposal") != assembled.model_dump(mode="json"):
        _mismatch()
    return assembled


def _inspected_proposal(value):
    result = deepcopy(value["assembled_proposal"])
    repair = value.get("repair")
    if repair:
        fields = repair.get("preserved_fields")
        if not isinstance(fields, dict) or set(fields) != {"extract", "capture", "content_scope", "framing"}:
            _mismatch()
        result.update(deepcopy(fields))
    return result


def _validate_record(record):
    outputs = record.get("_generation_outputs", {})
    for entry in record.get("attempts", []):
        value = outputs.get(str(entry.get("attempt")))
        if value is not None:
            if (any(entry.get(key) != value.get(key) for key in (
                    "generation_schema", "model_proposal", "assembled_proposal"))
                    or entry.get("proposal") != _inspected_proposal(value)):
                _mismatch()
        elif entry.get("attempt") is not None and entry.get("proposal") is not None:
            # A server candidate cannot bypass the narrow model boundary by
            # dropping its wire checkpoint after successful validation.
            _mismatch()


class SchemaAuthoring(IterativeAuthoring):
    def __init__(self, *args, **kwargs):
        self._fresh_pending = set()
        self._audit_pending = set()
        super().__init__(*args, **kwargs)
        if self.document.get("generation_schema_policy") != GENERATION_SCHEMA_POLICY:
            _mismatch()
        with Session(self.engine) as db:
            job = db.scalar(select(ParserWorkbenchJob).where(*self.worker._owned(self.identifier, self.owner)))
            resumed = job is not None and bool(job.result_ciphertext)
        if resumed and self.progress.get("generation_schema_policy") != GENERATION_SCHEMA_POLICY:
            _mismatch()
        self.progress["generation_schema_policy"] = deepcopy(GENERATION_SCHEMA_POLICY)
        for identifier, record in self.attempts.items():
            group = self.groups.get(identifier)
            # A removed parent's received outputs remain audit history. Its
            # exact source membership is stored in the encrypted checkpoint.
            for key, value in record.get("_generation_outputs", {}).items():
                origin = value.get("source_group") or group
                if (not origin or origin.get("group_id") != identifier
                        or str(value.get("attempt")) != key or value.get("attempt") not in record.get("calls", [])):
                    _mismatch()
                samples = self._samples_for(origin)
                _validated_checkpoint(value, origin, samples)
            _validate_record(record)

    def _samples_for(self, group):
        try:
            return [self.samples[self.aliases[value]] for value in group["case_ids"]]
        except (KeyError, TypeError):
            _mismatch()

    def persist(self):
        # The old author() adds its V3 checkpoint after our provider call. Bind
        # that checkpoint to the already-persisted actual wire response once.
        for identifier, record in self.attempts.items():
            outputs = record.get("_generation_outputs", {})
            pending = record.get("_provider_output")
            key = str(pending.get("attempt")) if isinstance(pending, dict) else None
            if pending is not None and (identifier, key) in self._fresh_pending:
                value = outputs.get(key)
                if value is None or pending.get("output") != value["assembled_proposal"]:
                    _mismatch()
                pending["generation_checkpoint_hash"] = value["checkpoint_hash"]
                pending["checkpoint_hash"] = common.digest({name: item for name, item in pending.items() if name != "checkpoint_hash"})
            for entry in record.get("attempts", []):
                marker = (identifier, str(entry.get("attempt")))
                if marker not in self._audit_pending:
                    continue
                value = outputs.get(marker[1])
                if value is not None:
                    entry.update({name: deepcopy(value[name]) for name in (
                        "generation_schema", "model_proposal", "assembled_proposal")})
        super().persist()
        self._fresh_pending.clear()
        self._audit_pending.clear()

    async def call(self, inputs, instructions, model, phase, group=None, feedback=None, record=None):
        if model is not RuleProposalV3:
            return await super().call(inputs, instructions, model, phase, group, feedback, record)
        samples = self._samples_for(group)
        descriptor = schema_descriptor(generation_profile(samples))
        output_model = MODELS[descriptor["profile"]]
        guide = instructions + GENERATION_INSTRUCTIONS
        value = None
        try:
            value = await super().call({**inputs, "generation_schema": descriptor}, guide,
                output_model, phase, group, feedback, record)
            # Real providers validate this already. Revalidate at the boundary
            # as well so adapters/mocks cannot return a broad runtime model.
            wire = output_model.model_validate(value.model_dump(mode="json") if isinstance(value, BaseModel) else value)
        except WorkbenchOutputError as exc:
            # A completed JSON document can still violate the narrow schema.
            # Keep it as an encrypted rejected model response, never as V3.
            if isinstance(exc.previous_rule, dict):
                record.setdefault("_generation_rejections", {})[str(self.attempt)] = {
                    "generation_schema": descriptor, "model_proposal": deepcopy(exc.previous_rule),
                    "assembled_proposal": None}
            raise
        except ValidationError as exc:
            if isinstance(value, (BaseModel, dict)):
                record.setdefault("_generation_rejections", {})[str(self.attempt)] = {
                    "generation_schema": descriptor,
                    "model_proposal": value.model_dump(mode="json") if isinstance(value, BaseModel) else deepcopy(value),
                    "assembled_proposal": None}
            raise output_error(exc, "schema", output_model) from None
        assembled = assemble(wire)
        source_group = {name: deepcopy(group[name]) for name in ("group_id", "case_ids", "waf_vendor")}
        checkpoint = {"attempt": self.attempt, "context_hash": _context(source_group, samples),
            "source_group": source_group, "generation_schema": descriptor,
            "model_proposal": wire.model_dump(mode="json"), "assembled_proposal": assembled.model_dump(mode="json"),
            "wire_details": deepcopy(self.wire_details), "repair": deepcopy(inputs.get("match_repair")),
            "correction": feedback is not None}
        checkpoint["checkpoint_hash"] = common.digest(checkpoint)
        record.setdefault("_generation_outputs", {})[str(self.attempt)] = checkpoint
        # This commit closes the received-response crash window before the
        # parent normalizes/stores a V3 checkpoint; recovery never resends it.
        self.persist()
        self._fresh_pending.add((group["group_id"], str(self.attempt)))
        return assembled

    def record(self, record, error, stage, group, correction, proposal=None):
        super().record(record, error, stage, group, correction, proposal)
        if self.attempt is not None and str(self.attempt) in record.get("_generation_outputs", {}):
            self._audit_pending.add((group["group_id"], str(self.attempt)))
        elif self.attempt is not None and str(self.attempt) in record.get("_generation_rejections", {}):
            record["attempts"][-1].update(deepcopy(record["_generation_rejections"][str(self.attempt)]))

    async def author(self, group, *, automatic=False):
        record = self.attempts.get(group["group_id"], {})
        calls = record.get("calls", [])
        entries = {entry.get("attempt") for entry in record.get("attempts", [])}
        if calls and calls[-1] not in entries:
            value = record.get("_generation_outputs", {}).get(str(calls[-1]))
            pending = record.get("_provider_output")
            if value is not None:
                samples = self._samples_for(group)
                assembled = _validated_checkpoint(value, group, samples).model_dump(mode="json")
                if pending is None:
                    pending = {"attempt": calls[-1], "output": assembled, "output_hash": common.digest(assembled),
                        "wire_details": deepcopy(value["wire_details"]), "repair": deepcopy(value["repair"]),
                        "correction": value["correction"], "generation_checkpoint_hash": value["checkpoint_hash"]}
                    pending["checkpoint_hash"] = common.digest(pending)
                    record["_provider_output"] = pending
                    self.persist()
                elif (pending.get("output") != assembled or pending.get("generation_checkpoint_hash") != value["checkpoint_hash"]
                        or pending.get("repair") != value["repair"] or pending.get("correction") != value["correction"]):
                    _mismatch()
            elif pending is not None:
                _mismatch()
        return await super().author(group, automatic=automatic)


async def run(engine, crypto, identifier, owner, profile, key, document, check):
    return await SchemaAuthoring(engine, crypto, identifier, owner, profile, key, document, check).run()


def prepare_application(session, state, result, job, crypto):
    from .parser_iterative_authoring import prepare_application as previous
    request = common._decrypt(crypto, job.request_ciphertext)
    frozen, _ = common.documents(session, crypto)
    validate_request(request, frozen, state, job.kind)
    if (result.get("request_hash") != common.digest(request)
            or result.get("generation_schema_policy") != GENERATION_SCHEMA_POLICY):
        _mismatch()
    samples = {request["case_map"][value["case_id"]]: value for value in request["samples"]}
    for record in result.get("group_attempts", []):
        outputs = record.get("_generation_outputs", {})
        for key, value in outputs.items():
            group = value.get("source_group")
            if (not group or group.get("group_id") != record.get("group_id")
                    or str(value.get("attempt")) != key or value.get("attempt") not in record.get("calls", [])):
                _mismatch()
            try:
                sources = [samples[identifier] for identifier in group["case_ids"]]
            except (KeyError, TypeError):
                _mismatch()
            _validated_checkpoint(value, group, sources)
        _validate_record(record)
    records = {record["group_id"]: record for record in result.get("group_attempts", [])}
    for group in result.get("groups", []):
        if group.get("generation_status") != "generated" or group.get("proposal_source") != "model":
            continue
        record = records.get(group["group_id"], {})
        # A retained subset can qualify a previously partial model proposal
        # without another model call. Require the actual wire-derived candidate,
        # rather than requiring the original attempt to have passed its old set.
        if not any(str(entry.get("attempt")) in record.get("_generation_outputs", {})
                and entry.get("proposal") == group.get("rule") for entry in record.get("attempts", [])):
            _mismatch()
    # Validation-only copies let the byte-frozen 10 partition/source/approval
    # checker run unchanged. Neither DB ciphertext nor the actual 11 hash is
    # replaced. The caller stores the real 11 result with all wire provenance.
    adapted_request, adapted_result = deepcopy(request), deepcopy(result)
    adapted_request["rule_contract_version"] = 10
    adapted_request.pop("generation_schema_policy", None)
    adapted_result["request_hash"] = common.digest(adapted_request)
    proxy = SimpleNamespace(id=job.id, kind=job.kind,
        request_ciphertext=crypto.encrypt_text(common.canonical(adapted_request)))
    previous(session, state, adapted_result, proxy, crypto)
