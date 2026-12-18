# Security analysis result v3

This is a result contract and candidate-instruction change, not an automatic
Production configuration upgrade. The implementation starts from `eea2527`.

## Conditional finalization in v2.51

For `waf-system-v2.51`, the existing boolean
`policy.disagreement_or_failure_becomes_inconclusive` is false and
`policy.verifier_policy_version` is `security-analysis-policy-v3`. Earlier
policies continue to require true. Read the final `verdict` independently of
`verifier.agreement`. Opposite decisive verdicts still lead to a hold.
A single decisive role can supply the result when the other abstains and
the grounded evidence, confidence, outstanding conditions and integrity
checks permit it. A technical Verifier failure can qualify only for checks
triggered solely by signature or WAF action differences. The stored roles,
evidence origins and actual failure information remain available. The
selection reason is recorded in the final step, outside the public result.

## Cross-role core response revision (2026-11-25)

The stored `AnalysisResultV3` contract below remains strict and unchanged.
New candidates may pin `evidence-display-editor-v3` and obtain the explicitly
typed `core-evidence-v2` response (`X-Evidence-View: core-v2`). This keeps the
same public v3 fields but changes response reference semantics: an issue may
refer to an equivalent representative authored by the other role. Its own
authorship, text and missing condition are preserved, and the representative's
actual origins are not expanded. Role evidence lists still contain only the
selected items actually contributed by that role.

An original strictly validated result, a new source-bound plan and an internal
original-ID-to-representative map are required. This is not a global relaxation
of stored-origin checks or a permissive historical-dictionary fallback. Old
display plans, approved configurations and retries retain their earlier
semantics. The old core-v1 description below applies to those earlier responses.
Confidence scores or separate certainty grades are not merge criteria. Different
actions, real preconditions and required source contributions remain separate.
No new model stage, public JSON field or migration is introduced.

See [the complete contract and validation scope](evidence_display_v3.md).

## Current v2.22 instruction revision (2026-11-12)

Only the [shared instructions](../agent/prompts.py) change. The absence of a
particular attack or a signature mismatch must not be expanded into evidence of
normal use; `normal_request` needs a concrete benign use or data meaning.
Sensitive targets are evaluated with their actions and manipulations, not a
filename alone. Missing observations caused by capture loss or truncation are
not proof of absence. Linking a decisive verdict to content evidence of the
same direction, and reconsidering the verdict when supports change, are model
instructions only, not a new code consistency guard or keyword postprocessor.

The v2.22 processing contract, forty pinned engine files and four display files
remain unchanged. The complete prior prompt file is preserved byte-for-byte as
`legacy_prompts_v222.py` and registered for exact baseline restoration. Content
hashes identify revisions within the same version label. Approved Production,
queued work and retries retain their exact saved instructions; the revised
candidate needs a new official evaluation and administrator approval. No new
LLM call, intermediate output, API field, DB migration, output-token limit or
timeout is introduced. No operational sample or user path is added to a prompt
or test fixture.

Including whitespace, fixed instructions change from 4,624 to 4,617 characters
and 9,224 to 9,181 UTF-8 bytes. Default Primary instructions change from 4,934 to
4,927 characters and Verifier from 4,958 to 4,951, excluding event data and the
output schema. These counts do not establish actual tokenizer savings, faster
execution or better judgment quality; real-model behavior remains unverified.

## Earlier v2.22 implementation: bounded relation deduplication (2026-11-12)

This candidate changes an internal recovery path, not public v3 JSON. After
complete, unambiguous JSON normalization, `executor_v222.py` invokes relation
recovery only when the original `SecurityAnalysisOutputV220` validation reports
`evidence_relation_invalid` and no other error. Only repeated identical integer
indexes and groups with exactly identical original representative/related-index
sequences may be deduplicated, preserving first occurrence and evidence order.
The original full strict codec and subsequent grounding still validate the
result. Evidence, interpretation, supports, verdict and required sources remain
unchanged. Self references, out-of-range indexes, invalid types, conflicting
supports and different groups are never guessed away or merged. Truncated JSON,
refusals and incomplete provider responses are not salvaged.

Safe local recovery makes no additional model call. Remaining errors use the
existing maximum of four complete-JSON generation attempts, including the first,
with fixed relation-specific feedback. A pure relation error does not force
shorter analysis merely because it recurs. Existing nonrelation, output-limit
and timeout recovery behavior remains unchanged. Retry metadata uses the
existing structure with version `structured-output-repair-v4`; successful
deduplication codes use the existing `json_normalizations` list only. No new
diagnostic screen, statistics field or public output field is introduced.

Frozen v2.20/v2.21 implementations and the four pinned display files are
preserved. The new `evidence-pipeline-v3` path is dispatched by
`python -m app.worker_entrypoint_v222` after encrypted-snapshot validation,
without global function replacement. Old failed-job retries retain their old
engine and instructions. New candidate promotion still requires approved
Ground Truth evaluation and administrator approval. That recovery implementation
did not change DB migrations, dependencies, judgment-prompt text, profiles,
output-token limits, timeouts or active Production configuration. Actual LLM
behavior and a 99% success target remain unverified. No automatic activation,
deployment or Git upload was done.
The compression and contextual-interpretation notes below are historical work
records, not a further prompt change in this recovery candidate.

## Source-bound evidence presentation (2026-11-11)

The public v3 fields and types are unchanged. Stored evidence, verdict, severity
and supports remain canonical and are never replaced by the optional display editor.
`evidence-display-editor-v1` chooses existing representative IDs and group
order only. Server validation preserves every ID, directional classification,
decision-issue association and required related source. Meaning equivalence is
still a model judgment; successful structural validation is not a quality score.

An additive migration `0030_evidence_display_jobs` stores encrypted snapshots,
input/output and source-bound display plans independently of completed results.
Existing approved configurations and retries retain their original revision.
New official evaluations must also finish the selected display jobs successfully
before review and promotion. Failed/unknown-completion jobs are not silently
resent or accepted for promotion. The existing worker process runs the bounded
display lane through `app.worker_entrypoint_v222`; no package or service is added.

Administrators use audited, no-store
`GET /api/v1/analyses/{analysis_id}/evidence-display` to read the saved plan and
validated source relationships. Service API keys cannot use this endpoint.
Reads never enqueue work or call a model. The canonical administrator sidecar
remains distinct from the public projection described below. Batch Excel retains
its five-items-per-direction limit. Live model quality and operational latency
have not been measured.

### Core evidence response, same v3 shape

POST and both single-result GET routes, UI, Markdown report, PDF and Excel use
the fixed read-only `core-evidence-v1` projection. This is a behavioral change:
`result.evidence` is the selected core subset, not the full saved collection.
Normally two or three existing items are selected. A real policy-used directional
anchor, important opposing interpretation, root decision-issue references and
required related-source closure override that soft target. No new descriptions,
sources, supports or role provenance are generated. Selected objects and IDs are
preserved exactly. Saved results and encrypted Agent Trace are not rewritten.

Role and policy `evidence_ids` are their original IDs intersected with the
selected set, never a different role's representative. An empty role list means
that role has no evidence selected into this response, not that it originally
produced none. Root `decision_issues` and their sources remain; a role issue is
included only when all its original references remain. A full-result
`evidence_presentation` mapping is not reapplied to the subset. Full-plan hashes
must not be checked against the projected object. `policy_hash` continues to
identify instructions, not the response bytes or full original reference list.

`X-Evidence-View: core-v1`, `X-Evidence-Status: completed|fallback|skipped|pending`,
`X-Evidence-Original-Count` and `X-Evidence-Returned-Count` describe this response
in HTTP headers, not additional JSON properties. Disabled/legacy editors use
the deterministic selection without a model call. Failed optional organization
uses the same bounded selection and exact-duplicate rules, not a return-all
fallback. Invalid canonical data fails with a content-free error rather than
inventing a new verdict. The v1 selector is immutable; a future selector revision
must be explicitly versioned instead of silently changing v1.

Pending display work is not a final response: external detail status is
`processing`, `result=null` even when the stored decision is completed. POST's
existing 300-second default/600-second maximum is one deadline covering both
analysis and selected organization. Expiry yields 202 and does not cancel,
fail or force fallback of a server job. A later read does not dispatch a model.
Report export while organization is pending returns 409. V2 compatibility is
derived after core-v3 selection, including its `analyst_assessment`, so changing
`result_version` cannot recover the full collection. Historical v2 data remains
historical and does not receive the `X-Evidence-*` core headers. Existing POST
version defaults are unchanged (service v2, admin v3;
GET v3). No additional table or migration is required for this projection.

## New executions

Candidates pinned to `waf-system-v2.15`, `waf-system-v2.16`, `waf-system-v2.17`,
`waf-system-v2.18`, `waf-system-v2.19`, `waf-system-v2.20`,
`waf-system-v2.21` or `waf-system-v2.22` generate
`waf-analysis-v3`. Approved
Production instructions, already queued jobs and failed-job retries retain
their encrypted pinned instructions. In particular, v2.14 remains available
unchanged; the v2.15, v2.16, v2.17, v2.18 and v2.19 prompt modules are also frozen byte-for-byte. Test and
Production share the selected instruction content; changing
Production still requires an approved official evaluation and administrator
review/apply.

Every object in v3 has a declared model with `additionalProperties: false`.
Worker finalization and optional evidence organization validate the complete
result before storage. The API also rejects malformed v3 records without
falling through to its historical-object reader. Input Schema extensions are
not affected by this output restriction.

`result.evidence` is the only canonical evidence list. Each item has
`evidence_id`, `field`, `excerpt`, `interpretation_ko`, required `supports`,
`origins` and `source_spans`. Supports values are:

| Value | Korean label | Meaning |
| --- | --- | --- |
| `attack_request` | 공격 요청 근거 | Supports an attack-attempt/security-policy-violation interpretation; not proof of compromise |
| `normal_request` | 정상 요청 근거 | Supports a normal application/business-data interpretation; not automatically a false-positive verdict |
| `context` | 참고 내용 | Relevant observation without a directional conclusion |

Each role can select up to five source candidates. Both roles contribute up to
ten source-validated items, including opposing interpretations. The established
final-policy subset remains at most five items and is recorded by reference in
`policy.decision_evidence_ids`. Role records use `evidence_ids`, not duplicate
evidence collections. No majority vote, WAF-action inference or keyword
classification is introduced. Source occurrence, field and submitted continuous
span checks remain mandatory.

`decision_issues` contains recorded `point_ko`, `evidence_ids`,
`missing_condition_ko` and role origins. Invalid/disconnected issues are not
revived. Missing prerequisites are null for decisive role outputs. Technical
holds retain server diagnostics instead of inventing missing business data.

`summary_ko` describes request observations and security meaning, without a
verdict declaration or a generic follow-up checklist. Incomplete, conflicting
or unverified analyses use a conservative neutral summary; the original role
interpretations remain in encrypted trace. The UI and exports show the final
hold reason separately. They never promote a reference verdict or a single
role's disputed interpretation to the final verdict.

The model's v3 wire schema places evidence before `verdict`. The frozen v2.15
order puts all analysis first; v2.16 keeps signature comparison, evidence and
summary first but moves verdict-dependent severity and decision conditions
after the verdict. This changes no pinned legacy schema or analyst-facing
analysis-then-conclusion layout.

## Candidate v2.21: output recovery and source roles

The public `waf-analysis-v3` shape is unchanged. The new candidate reuses
`SecurityAnalysisOutputV220` internally; no additional model fields or public
analysis fields are introduced.

- Complete JSON may lose a UTF-8 BOM or one whole Markdown JSON fence before
  strict domain validation. Duplicate keys, non-finite numbers, incomplete JSON,
  guessed values and ambiguous prefixes are not accepted. Existing retry,
  generation budget, provider refusal and incomplete-response gates remain.
- Internal source catalog v4 marks canonical `signature` / `event.signature`
  metadata `allowed_supports=["context"]`. Both initial and corrected selection
  are checked against server provenance. Unresolved directional uses and their
  dependent claims are excluded, not silently relabeled. The signature remains
  available for `signature_assessment`. Payload values and extension fields
  with the same name or text are not removed.
- `/@/` is a possible collection delimiter, not an attack indicator or a safe
  allowlist. The shared instructions distinguish collection layout from actual
  request values; raw data and parser behavior remain unchanged.
- `input_truncated=true` is still recorded and may request independent
  verification; it does not itself force `inconclusive`. Retained concrete
  evidence may support a decisive result. Absence of visible attack text is not
  sufficient normal-request evidence. Actual capture defects that affect normal
  evidence, missing decisive context and required verification failure or
  disagreement retain their existing restrictions.

The immutable v2.20 implementation remains byte-identical. A dispatcher reads
the encrypted prompt snapshot and chooses the original engine or an isolated
v2.21 engine without monkeypatching module globals. New candidates pin the v2
pipeline manifest; existing approvals, queued work, retries and old v1 manifests
are not rewritten. Production still requires official evaluation and explicit
administrator promotion. Runtime quality and speed require actual model tests.

The historical unpromoted v2.21 candidate's instructions were compacted without
changing this execution contract or any pipeline artifact. Shared fixed text is
5,019 → 4,236 characters; full default Primary/Verifier instructions are
4,546/4,570 characters (including whitespace, excluding event JSON and output
schema). Saved administrator policies, roles and input-budget calculation are
unchanged. `legacy_prompts_v221.py` preserves the original instruction file.
The version label alone is not a content identity: `fixed_rules_hash` and
`instructions_hash` distinguish the revisions. Queued work and retries retain
their encrypted original instructions, and baseline reconstruction requires an
exact, unique version/content-hash match. Missing or ambiguous matches fail
closed. Existing evaluations and approvals do not qualify the compacted text.
No actual model, tokenizer, latency or accuracy improvement is claimed.

## Submitted-source blocks and evidence links candidate v2.20

Current v2.38 candidates retain the flat v2.36 wire fields and allow required
dependencies across attack/normal support classifications. Mixed labels alone
are not an execution error, an interpretation conflict or a reason to invoke
Verifier or force a hold. Exact sources, reference integrity, dependency closure
and decisive-request anchors remain mandatory. Integrated meaning stays in the
representative's existing `interpretation_ko`; the editor selects existing text
and never merges opposite support classifications. Public v3 fields are unchanged.
Only new internal records use `evidence-relations-v2` and versioned display
processors. Historical v1 relations and pinned executions keep their old rules.
The following describes the original v2.20 contract.

V2.20 uses `agent-input-v2` and `evidence-selection-v3`. Every submitted
payload character belongs to one exact source block of at most 300 characters;
there is no additional `event.payload` copy. The full serialized input budget
and the existing c1..c999 source ID format remain bounded. Omitted original
ranges stay omitted and must not be read as adjacent. A complete source catalog
does not mean the complete original payload fit the model context. Metadata
candidate omission is explicitly distinguished from payload coverage. Decoder
hints refer only to actual submitted source occurrences and remain derived,
untrusted observations rather than execution evidence.

The independent internal `SecurityAnalysisOutputV220` adds only bounded
`evidence_relations` indexes. Integrated explanations live in the existing
representative evidence's `interpretation_ko`; related evidence keeps its own
direction and contribution. Both the representative and related sources count
toward the existing five-item role limit. The server maps links through final
corrected source IDs and canonical role origins. Missing essential sources,
explicit reanalysis requests and ambiguous canonical self-links cannot leave
an accepted integrated explanation without its required sources. Independent
valid evidence and encrypted original outputs are preserved.

The public v3 result and request schemas are unchanged. Links are stored only
in the encrypted finalize output as `evidence-relations-v1`. An audited,
administrator-only internal read endpoint returns validated references to the
canonical evidence; it is not a service API Key capability or a public OpenAPI
extension. An unavailable link record falls back to individual evidence in the
UI, without inventing or discarding explanations. External v3 consumers receive
the evidence and explanations, but not machine-readable link groups. The old
same-source duplicate editor presentation is not repurposed as this structure.

Prompt snapshot v2, candidate configuration v3 and execution snapshot v5 pin
the `evidence-pipeline-v1` implementation manifest in existing storage. Changed
artifacts invalidate the new candidate, baseline restoration and retry instead
of silently changing their meaning. Older snapshots keep their original
contracts and instructions. Parser engines and independent Verifier policy
remain unchanged. No DB migration, new runtime dependency, default additional
LLM call, or automatic Production activation is introduced. Offline synthetic
tests do not establish real-model quality, token savings or latency reduction.

## Removed generation work

V3 does not generate `tuning_recommendation`, `analyst_checks`,
`recommended_checks`, `conflicting_evidence`, or the duplicated
`analyst_assessment` collection. Actual hold conditions remain in
`decision_issues`; collection/validation/execution problems remain in
`diagnostics`. The evidence editor organizes evidence only; it cannot change
meaning, support direction, source text, severity or verdict.

`interpretation_conflict` is an explicit boolean for genuinely incompatible
interpretations. It replaces the free-text conflict-list trigger, not a test
for the presence of both support directions. The policy version is
`security-analysis-policy-v1`. The retired advisory-only trigger
`tuning_recommended` is recorded in `policy.retired_verifier_triggers`.
For v2.15/v2.16 all other existing verifier triggers and failure/disagreement
hold rules remain.
Performance comparisons must report call-count changes separately from per-call
generation or local processing improvements.

### Parser status is diagnostic-only in v2.17

The v2.17 candidate retains the exact v2.16 model instructions, result schema,
input-integrity checks and parser engines. Its server trigger policy is
`security-analysis-policy-v2`; `policy.retired_verifier_triggers` contains
`tuning_recommended` and `parser_incomplete`. Both `partial` and `failed` remain
visible in parser history, warnings and `diagnostics.input_signals`, but no
longer independently request Verifier execution. Other triggers, source
grounding, integrity guards and failure/disagreement holds are unchanged.

The fixed rules revision is pinned in the existing encrypted snapshot and
candidate configuration digest. Older/unknown revisions keep the legacy
parser trigger. Approved Production, queued jobs and retries are not silently
upgraded by deployment. Apply this policy through official evaluation and
administrator review/promotion; synthetic offline tests do not establish
operational accuracy or latency savings. No migration, new dependency, public
request parameter or additional model-output field is introduced.

### Shared judgment guidance candidate v2.18

V2.18 changes only the shared judgment definitions, analysis guidance and the
normal-evidence instruction. A missing attack technique is not itself normal
request evidence; malicious probing and unauthorized-access attempts are also
considered in the request context. A management path or filename alone does not
establish an attack, and concrete normal data does not always require separate
business specifications or proof of authorization.

Role-specific text, editable policy defaults, input budgeting, source candidates,
source grounding, repair, result schemas and wire order, parser engines,
request-integrity-v3, evidence editing and the v2.17 server policy are unchanged.
V2.18 also keeps parser status diagnostic-only with
`security-analysis-policy-v2`. The original v2.17 module is preserved as
`legacy_prompts_v217.py`; approved Production snapshots, queued work and retries
keep their original instructions. Deployment alone does not apply this candidate
to an approved Production configuration. Official evaluation and administrator
review/promotion remain mandatory. No actual-model quality validation,
operational application or redeployment has been performed for this change;
offline contract checks do not demonstrate improved judgment quality.

### Evidence guidance and identifier exclusion candidate v2.19

V2.19 updates the shared `supports` and `interpretation_ko` guidance and uses
`evidence-selection-v2` for its source catalog. Catalog v2 keeps the v1 item
shape, source-ID output contract and source-occurrence checks. It excludes only
the event's top-level `event_id`, `source_system`, `company_name` and `waf_vendor`
from citation candidates. Their values remain in the existing bounded model
event input, stored history and UI; existing parser inputs are unchanged. This
is not masking or input deletion. Occurrences inside payload text and identically named fields inside
`extra_fields` are not excluded. Signature, event name, WAF action, IP addresses
and ports remain eligible under the existing bounds and source checks.

The new exclusion policy is selected only for executions explicitly pinned to
`waf-system-v2.19`. Earlier source-selection revisions, including v2.18, retain
catalog v1 and their original instructions. Unknown revisions do not opt into the new
exclusion policy. The catalog still allows at most 48 items, each excerpt at
most 300 characters, under the existing 8,192-character maximum catalog budget.
For v2.19, a missing or mismatched catalog fails before the model call with
`evidence_selection_catalog_invalid`; it cannot fall back to field/excerpt output.
Candidate omission is not evidence of attack absence. Removing four known
identifiers does not classify all custom fields or establish semantic evidence
correctness.

The server does not rewrite support directions according to field names, add
a field-purpose classifier or introduce extra model calls. Editable policy,
role-specific text, public result schemas, parser engines, integrity checks,
grounding and repair, final-verdict policy and evidence editing remain unchanged.
V2.19 retains the v2.17 diagnostic-only parser policy. Approved Production,
queued work and retries are not upgraded by deployment; official evaluation
and administrator review/promotion are required. Actual-model quality testing,
Production activation and redeployment have not been performed for this change.
No DB migration, public API schema change or new dependency is introduced.

## Service API transition

`GET /api/v1/analyses/{id}` defaults to **canonical v3** for both service keys
and administrators. `result_version=v3` is optional; explicitly pass
`result_version=v2` to request the compatibility response. POST behavior is
unchanged: service keys default to v2 compatibility at `POST /api/v1/analyses`,
with `result_version=v3` available as an opt-in; administrators default to v3. This setting
changes serialization only; it neither selects instructions nor reruns a model.
Stored legacy results retain their original version even if v3 is requested.

The compatibility response has the old five-item policy evidence shape and a
read-only `analyst_assessment` projection of the ten-item classified collection.
Its supports values map to `true_positive/false_positive/context`. Retired
check lists are empty and its tuning recommendation is disabled. These are
documented compatibility placeholders, not additional LLM output. The projection
is never persisted, evaluated, promoted or fed to an Agent. Do not treat the
version label alone as proof that old and new wire shapes are interchangeable.

## Display and downloads

Web, Markdown, PDF and Excel use the same canonical evidence interpretation.
Historical supports values receive an explicit display-only mapping; missing
classification remains unclassified. Stored historical JSON is never rewritten.
Full HTTP, Agent Trace access controls, audit, URL state, retry and themes are
preserved.

New Excel column names are `evidence_attack_request`,
`evidence_normal_request`, `evidence_context`. Old selected names
`evidence_true_positive` and `evidence_false_positive` remain accepted as input
aliases but produce canonical English headers. Each group remains Top 5,
separated by `\n---\n`; selected membership, complete input fields and the column
guide sheet remain unchanged.

## Local processing optimization

- Completion waiting polls status only, with the same source/purpose visibility;
  full reviews/evaluation/retry metadata is loaded once for the response.
- Queue selection reads candidate IDs; only the claimed row loads large blobs.
  Empty-queue preflight avoids the writer lock. The actual claim and shared
  capacity check still run under the original lock.
- Payload fitting reuses signature search; bounded source searches avoid large
  substring copies. Candidate/hint lengths are accumulated with final exact JSON
  budget validation. Decoder Unicode-marker checks short-circuit only when
  logically impossible; unmarked Base64 is still examined.
- No cross-request raw cache, reduced crypto/audit, changed decoder limits,
  weakened durability, bypassed source validation or cached egress permission.

HTTP client sharing across roles and adaptive shared-slot polling remain deferred:
their loop/thread ownership and latency/DB-load tradeoffs need measurements before
changing them. No new operating dependency, DB column or migration is introduced.
Existing fresh-database and upgrade/data-preservation migration tests passed in
isolated containers. No migration was run against the deployed database.

## Focused remediation candidate — v2.16

This candidate changes no public v3 output fields. The v2.15 wire schema stays
frozen. After the focused diagnosis below identified dependent-field
inconsistencies, v2.16 uses a separate wire model: signature comparison,
evidence and request summary precede the verdict; severity and the missing
decision condition follow it. The existing value/severity/condition validators
remain mandatory. Error-specific recovery feedback applies only to the new
candidate and does not tell the model to change its verdict to pass validation.
This is an evidence-informed mitigation, not proof that field ordering caused
the earlier failures or that the mitigation improves model behavior.

Only executions explicitly pinned to v2.16 receive `request-integrity-v3`:

- A bounded, local JSON inspection distinguishes identical scalar values,
  differing scalar values and comparisons that cannot be established. It
  checks complete syntax, object scope and JSON types, without executing,
  decoding or retaining values in diagnostic metadata.
- Unsupported/incomplete framing, unverifiable byte lengths, inspection limits,
  invalid suffixes or partial model submission cannot produce an equality or
  difference claim. Numeric representation changes and containers remain
  uncomparable. Full-capture proof spans must be submitted to the model.
- The new observations are hints, not normal-verdict restrictions or automatic
  attack/normal decisions. Existing guard codes, bounded resources, encryption,
  grounding, independent Verifier and failure/disagreement policy are unchanged.
- Short instructions distinguish structure anomalies from malicious intent,
  reject ordinary-header/test-cue presence as normal evidence, and require
  Korean signature-comparison descriptions while preserving source quotations.

The default integrity helper remains v2. Frozen v2.15 and older pinned
executions/retries continue their earlier preprocessing and instructions.
No new model stage, result field, dependency or migration is added. A candidate
instruction improvement is not a measured model-quality improvement.

## Validation boundaries

Offline synthetic tests and fake provider transports verify contracts and control
flow, not actual Gemma/Qwen/OpenAI quality or production speed. Compare the same
input/model/concurrency: processing and queue times, server-slot wait, output
tokens, retry/verifier/editor rates, failures, holds and false-negative/positive
outcomes. Existing profiles must be exercised with the new actual schema before
the formal Production promotion. Paid/external calls and internal-data transfer
require separate authorization.

`backend/scripts/compare_security_analysis_v3.py` provides an opt-in, resumable
comparison of the same 30 repository-whitelisted synthetic inputs (10 each of
Medium, Hard and Parser Stress) against v2.14 and the current candidate. Both use the same
profile, editable policy, conditional Verifier and enabled Evidence Editor.
Default execution is a no-network plan, without reading runtime configuration.
Actual calls require `--execute-model-calls`; the source database remains
OS read-only and query-only and execution uses an in-memory scratch database.
Source profile/approval/verification/egress authority is reread before every
request, including retries. Credentials are never written into output files.
The tool checks for live server idleness but cannot atomically reserve shared
live slots; its times are diagnostic comparisons, not a concurrency benchmark.
Synthetic reference labels are not approved expert Ground Truth and cannot
authorize Production promotion.

`--diagnostic-ten` instead runs exactly ten unique inputs against frozen v2.15
only, with its fixed-instruction and strict wire-schema hashes checked before
reading the source database or making calls. It includes the five changed
cases from the earlier comparison, an English-description case and four stable
controls. This is a post-hoc cause investigation, not an unbiased quality set.
It records recovery kinds (`schema_correction`, `compact_output`,
`timeout_recovery` or unrecorded), safe validation paths/types, retry duration,
mandatory-stage failures and technical holds. Nested citation-repair attempts
are counted once. Provider text, invalid values, exception context and runtime
credentials are not exported. Earlier checkpoints are never overwritten;
resume requires an identical code/configuration/selection manifest and summaries
are immutable, content-addressed revisions.

The model-output field ordering and closed-object schema are consistent with
the [official OpenAI Structured Outputs guide](https://developers.openai.com/api/docs/guides/structured-outputs).

## Observed validation — 2026-10-28

The authorized diagnostic comparison used `gpt-5.4-mini` with the same 30
synthetic inputs, current preprocessing, profile and editable policy for both
instruction versions. It used scratch storage only and made no Production/Test
assignment changes. The references contain 12 attack, 12 normal and six hold
labels; they are not approved expert Ground Truth.

| Observed measure | v2.14 | v2.15 candidate |
| --- | ---: | ---: |
| Completed / failed analyses | 30 / 0 | 30 / 0 |
| Reference matches | 23 / 30 | 23 / 30 |
| Median processing time (seconds; no queue) | 13.5635 | 17.5355 |
| P95 processing time (seconds; no queue) | 16.373 | 29.401 |
| Conditional Verifier executions | 27 | 26 |
| Failed Verifier stages (safely held) | 0 | 1 |
| Evidence Editor model executions | 26 | 25 |
| Structured-output recovery retries | 3 | 40 |
| Citation repairs | 0 | 0 |
| Reported input tokens, including retries | 321,719 | 415,666 |
| Reported output tokens, including retries | 50,764 | 66,599 |

This run does **not** demonstrate a latency or accuracy improvement. The shorter
candidate instructions were offset by additional recovery generations. The old
checkpoint field is named `schema_retries`, but it also counts compact-output
and timeout recovery; those checkpoint files do not distinguish the causes.
It would be incorrect to call all 40 retries schema-validation errors. The
recorded total retry counts are exact for this run because no citation repair occurred;
older comparison-harness checkpoints with citation repairs can undercount nested
schema retries. Provider token counters are not a billing statement. Both
versions use the optimized current preprocessing, so this comparison does not
measure the local-code optimization against the original implementation.

The candidate retained the new summary/classification contract in all 30 saved
results, but there was one normal-reference request classified as an attack.
Its identical duplicate JSON values were interpreted as malicious parser
confusion; exact source validation cannot validate that semantic conclusion.
The old version held this particular case because its roles disagreed. This
single non-deterministic comparison cannot establish which change caused it.
Another normal-reference request was held after its Verifier exhausted output
validation retries. An analysis marked completed does not imply that every
model stage succeeded. Two candidate signature-comparison descriptions also
contain English-only sentences, and some normal-request evidence overuses
ordinary headers or synthetic fixture cues; these remain quality-review items.
All six reference-hold cases still require expert review: each version gave a
decisive answer to five of them. A smaller hold count is not automatically an
improvement.

Production remains on its approved pinned instructions. The candidate needs
retry-cause analysis and focused semantic evaluation before formal promotion;
these synthetic results are not permission to activate it.

### Focused retry diagnosis — frozen v2.15, ten cases

The separately authorized `gpt-5.4-mini` run completed all ten selected synthetic
cases with no failed mandatory stage and no technical hold. Its recorded 12
additional output generations were all `schema_correction`, with these safe
validation codes:

| Recorded constraint | Occurrences |
| --- | ---: |
| Decisive verdict also supplied `decision_issue.missing_condition_ko` | 10 |
| Inconclusive verdict used severity other than `UNKNOWN` | 2 |
| Compact-output / timeout recovery | 0 / 0 |
| Citation repairs | 0 |

There were seven conditional Verifier and seven Evidence Editor calls. Median
processing time was 16.524 seconds and P95 was 26.121 seconds; additional output
recovery call intervals totaled 51.356 seconds. That total excludes initial
failed-call time and is not an exact measure of wasted time. Reported usage was
125,736 input and 19,261 output tokens, not a billing statement.

Eight final verdicts matched the synthetic references. The two mismatches were
a normal reference held by role disagreement, and a hold reference classified
normal. This targeted, outcome-informed sample is not an accuracy estimate.
The identical-duplicate-value case now classified normal under the same frozen
v2.15 rules, illustrating generation variability rather than a measured v2.16
improvement. These observations do not retroactively identify every cause of
the earlier 40 recoveries.

Validation issues are safely bounded to twelve per attempt; generic unknown
validation errors remain unknown rather than reconstructing provider text.
The original 30-case comparison was not overwritten. Diagnostic records and
their immutable summary are in
`/tmp/waf-security-v215-diagnostic.ZFGu58/run/summary-0779025336f2873d5678.json`.
The diagnostic used the frozen v2.15 schema and preprocessing, not the new
v2.16 candidate. The latter still needs an authorized actual-model comparison;
no additional candidate calls or Production/Test changes were made.

## Initial v3 implementation checks

- The full backend suite ran in four disjoint groups. Three historical
  prompt-literal assertions were corrected to test the frozen v2.14 rules;
  the affected modules and latest result/export contracts were rerun together
  (131 passed, two release-only PDF checks skipped in that offline batch).
- The final PDF/layout/result-contract batch passed 67 checks with real local
  Light/Dark PDF generation. One optional prepared-sample test was excluded
  because its separate `/preview` fixtures were not mounted. No Chromium,
  external fonts or downloads were used for PDF generation.
- The hardened comparison harness passed eight offline tests, including
  read-only source enforcement, metadata redaction, nested retry accounting,
  resume configuration checks and immutable summary revisions. No additional
  paid calls were made for this harness update.
- Frontend: 582 tests passed; application and shared report builds passed.
  The existing large JavaScript-chunk warning remains.
- Browser: 50 synthetic screenshots/checks passed across SK/Light/Dark,
  KR/EN, desktop/mobile, keyboard/focus, source links and reports. Desktop,
  mobile and generated PDF images were visually reviewed.
- No new operating dependencies or DB migrations; no deployment, Git commit,
  push or Production configuration changes were made.

## Focused remediation checks — 2026-10-28

- The targeted candidate/frozen-schema/provider-transport/input-integrity/harness
  regression batch passed 99 checks. The v2.15 strict wire-schema hash and
  historical recovery-message golden hashes remain unchanged. Both providers
  were exercised with fake transports, not actual candidate model calls.
- The complete backend suite ran in four disjoint groups: initially 2,962
  passed, one failed and one optional prepared-PDF-fixture check skipped.
  Real local Light/Dark PDF rendering was enabled. Fresh and existing-database
  preservation migration tests also passed independently.
- The single failure was the mocked 150-case profile validation: 149 completed
  and one failed. It passed an isolated rerun before any code change. Its
  original per-case exception was not retained, so the cause is not proven.
  The fixture did share one in-memory SQLite/StaticPool DBAPI connection
  between analysis and heartbeat threads, which permits transaction interference.
  This threaded test module now uses separate file-backed WAL connections like
  deployment; its full 19 tests passed, including all 150 analyses with a
  heartbeat every 0.1 seconds and an explicit connection-isolation check.
  Only that test module changed after the full run; no production DB/worker
  behavior was changed for this test-environment correction. Final unique
  coverage is 2,964 passing backend cases and one optional fixture skip, across
  the initial run and affected-module rerun, not a second complete-suite run.
- Frontend: all 582 tests, application build and shared report build passed.
  The pre-existing large JavaScript-chunk warning remains. This follow-up
  changes no frontend source; the earlier browser checks were not rerun.
- Actual calls were limited to the separately approved frozen-v2.15 ten-case
  diagnosis above. The v2.16 candidate's model quality, retry reduction and
  processing-time effect remain unverified, including on Gemma/Qwen.
- No public result fields, DB migrations, dependencies, Production/Test
  assignments, deployments or Git commits/pushes were added by this follow-up.
