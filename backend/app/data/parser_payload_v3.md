# Payload normalization and parser workbench v2

## Code parser comparison

Parser Management compares bundled HTTP parser versions on the same log using local code.
Choose a pasted log, an Evaluation Dataset version or an accepted case from
a Test. `POST /api/v1/admin/parser-workbench/compare-code/dataset` compares the
full saved membership of a dataset version (up to 5,000 items). It returns each
parser's status counts and case statuses in dataset order. The result view uses
the single-log comparison to load extracted fields and source positions for the
selected case. Each request records an access audit. The existing Production
review comparison stores encrypted evidence for approval on the current baseline.

The comparison workspace keeps the searchable log list, the selected raw log
and the extracted fields on the same screen. For a saved Test, the administrator
log inventory lists accepted case names and current analysis IDs in case order.
Raw content is loaded only when a case is compared. In New Test, the administrator
candidate catalog reuses or registers bundled parser versions, including HTTP v7,
so a newly installed parser is selectable before running a comparison.

HTTP v5 recognizes actual line breaks and stored `\r\n`, `\n`, `/@/`,
`#015#12` and `#015#012` between a recognizable request line and headers. The
parser reads the headers and starts the body only when it finds the blank
separator. Unconfirmed framing leaves the result partial. Body text and source
positions remain in the original log's coordinates. HTTP v5 is a standalone
candidate that can be registered and selected for an Official Test.

HTTP v6 adds `body_status` to distinguish `present`, `absent` and
`unrecognized`. A fully read header block that ends at the capture boundary
with no positive body declaration can have an absent body even if the log
omits the blank separator. A confirmed body region containing only `/@/` or
`" /@/` is recorded as empty if the headers do not declare a body. Source text
and the range of the excluded marker remain available. The rule preserves
the marker inside a longer body and keeps declared-but-missing body data
unrecognized. An absent body refers to the capture and does not establish
whether the live request was fully collected.

In Parser Management, HTTP v6 counts a recognized request with an absent body
as recognized when the only structural warning is the omitted blank separator.
The parser's original status and warning remain visible in the details.
The dataset counts and selected log use the same comparison status. The query
cell distinguishes missing parameters on a recognized target from a target
whose query could not be read.

HTTP v7 is one selectable engine for direct requests and requests with a device
preamble. It reuses the v6 reader for the HTTP part. The selection, hash and
execution trace stay on v7. Only the first 32,768 characters can precede the
request. Inputs longer than 262,144 characters retain the direct reader's
behavior. Detection requires an intact request line and a supported boundary.
The detector skips ambiguous candidates and does not search a recognized
request's body for a replacement request. A known flat metadata-only record
has no request evidence. Unrecognized raw inputs retain the original fallback.

The administrator comparison and encrypted trace can include
`request_partition` with status `separated`, `metadata_only` or `ambiguous`.
Only verified partitions carry spans. Offsets refer to Unicode characters in
the original capture, with an exclusive end. Batch summaries contain no
source values. v2.49 and v2.50 fit input on the request region and translate
selected evidence, decoding and integrity positions back to the original
coordinates. In v2.50 both roles receive an optional HTTP field index that
references the submitted source IDs. The index cannot displace excerpts or
change their positions. It is internal to model input, with no API v3 change.

## Versioned scope

Rule work uses `vendor-payload-v4` for earlier baselines and `vendor-payload-v5`
for baselines that use the common HTTP v4 parser. The input remains the
normalized event's payload. The normalization contract is read-only and
separate from API input-schema admission. Each vendor format maps observed data
to the common fields. Rule generation runs in a separate administrator job.

Existing vendor-http-v2, vendor-payload-v3, capture engines, approved Production and historical
execution snapshots remain unchanged. New bundles retain old v1 HTTP rule
definitions without rewriting them. Changed rules require explicit revisions.

## HTTP version recovery in the common parser

`generic-http-v4` is a selectable parser candidate. It reads the HTTP version
at the end of an already recognized request line when the log represents that
boundary as literal `\r\n`, `\n`, or `#015#012`. It also accepts `/@/` there when
followed by a header name and colon or the end of the input. Spaces and tabs may
surround `/@/`.

The version and request line point to exact ranges in the original payload.
Only the missing protocol warning is removed. The result remains `partial`
and retains the existing header and body values. Stored separators are left
in the original payload. Parsing those separators as header and body framing
requires a confirmed capture format.

Select **Generic HTTP v4** under **Create parser → Work settings → Baseline
parser**. If it has not been saved yet, **Add HTTP version recovery** registers
and selects it. This starts from the common parser. To carry forward existing
vendor rules, select their saved bundle as the baseline.

With a `generic-http-v4` baseline, preview, validation and the saved test
candidate use the same common parser when no vendor rule qualifies or the
results conflict. The saved candidate uses `vendor-payload-v5`. Its encrypted
definition binds the fallback parser and its content hash. Work derived from a
v5 bundle carries forward its vendor rules and the same fallback.

Existing vendor bundles keep their pinned fallback. The Production review
checks that the reviewed baseline matches the current Production parser and
requires a passing Official Test before a candidate can be applied.

## Framing is explicit

The literal /@/ has no special meaning by default, regardless of position,
repetition or absence. The default framing kind is none.
This unchanged default protects previous rules and unknown formats. In the
agreed device log format, `/@/` is a collection token rather than request data;
new model authoring proposes its positions and roles. The confirmed rule, not
that authoring assumption alone, authorizes runtime boundary handling.

- terminal_marker excludes one exact configured suffix of an extracted capture
  only when its role has been confirmed. Other occurrences remain unchanged.
- reserved_separator supports the explicitly confirmed /@/ HTTP capture format
  only when the bounded scanner recognizes the request line and header boundary.
  Ambiguous formats must not enable it. Actual request-target/body values are
  not globally replaced or concatenated across excluded boundaries.
- The LLM proposes framing but cannot approve it. Scope and framing confirmation
  are authenticated user data outside the model proposal.

Body-only scope and non-none framing require their human confirmations before
runtime use and candidate creation. Original payload and original character
positions are preserved; derived excluded spans are recorded separately.

### Stored separators and optional end markers

New `parser-rule-proposal-v3` rules add `capture_layout` framing. This describes
roles directly, without requiring the operator to classify a token as an escape
encoding or write a regular expression:

```json
{
  "kind": "capture_layout",
  "line_separator": "#015#012",
  "terminal_marker": "/@/"
}
```

`line_separator` is an exact literal string up to 64 characters, not executable
code or a regex. `terminal_marker` is an exact literal suffix up to 256
characters. Either may be null, but not both. The same `/@/` token may have both
roles. Different tokens containing one another, control characters, surrogate
characters, Unicode line/paragraph separators and whitespace-only tokens are
rejected. Meaningful leading/trailing spaces are preserved, never trimmed.

The terminal marker is excluded once when present; its absence is permitted.
When the same token serves both roles, an established HTTP head boundary takes
precedence. A final head separator is not consumed as an additional end marker;
only a trailing occurrence outside that boundary is excluded as a suffix.
This differs deliberately from the previous, strict `terminal_marker` framing,
whose behavior remains unchanged. Structured HTTP head separators are interpreted
as derived line boundaries, never deleted and concatenated. Actual HTTP line
breaks take precedence, and unresolved mixed or ambiguous structures fall back
without rewriting the original. `capture_layout` requires the default capture
options, and human framing confirmation before runtime use or candidate saving.

For HTTP captures ending with an otherwise empty body followed by `/@/`, the
confirmed suffix is excluded and the collected body is `""`/`absent`, with a
zero-width original source span. The UI says “수집된 본문 내용 없음”. This does
not prove that the original network request had no body or was fully captured.
A marker-only input is not accepted as proof of an empty body-only capture.

Body-only scope permits an optional end marker but no HTTP line separator.
The body remains a single unmodified original-source value, minus the confirmed
terminal suffix. Multipart inner-part splitting, arbitrary field remapping and
body escape decoding are not introduced. Intermediate body text is not globally
removed or silently joined across boundaries.

New rules use `vendor-parser-bundle-v3` and `vendor-rule-selection-v3`. Earlier
v1/v2 definitions and their confirmations are carried forward unchanged and
execute with their historical semantics. The separate `vendor-payload-v4`
artifact includes its new schema plus the previous engine artifact. Previous
engine files and hashes, queued analyses and approved Production are untouched.

## Closed contract

The preceding parser-rule-proposal-v2 adds content_scope and framing to bounded match, extract,
capture, name, reason and limitations. vendor-parser-bundle-v2 fixes
vendor-rule-selection-v2, server-assigned vendor identity, revisions and format
confirmations. Python code and arbitrary transformations are not executable.

Scopes:

- http_request keeps the previous full HTTP qualification.
- http_partial supports an observed method and target with original positions,
  even without a protocol/header terminator. Arbitrary header-only fragments
  are not independently normalized in this release.
- body_only maps an explicitly confirmed body without inventing HTTP fields.
  An empty JSON string remains outside the pinned extractor's nonempty limit;
  an explicitly empty HTTP body is still recognized separately.

### Plain text and multipart bodies

Payload content need not be JSON. A confirmed body-only format may contain
plain text, XML, form data or multipart-looking text, including a partial body.
When the whole payload is the body, use `body_only` and `extract.kind=raw_payload`
rather than inventing a JSON key or requiring an HTTP request line. Preserve
every received character, including repeated padding, literal `/@/`, part
headers and an unfinished ending. Body-only scope still needs human confirmation;
non-JSON content alone does not prove which HTTP fields were not collected.

For a successful body-only capture, the existing `parse_status=partial` describes
the limited collection scope, not a failed body extraction. Check per-field
normalization and source-position diagnostics separately. Multipart part headers
are not HTTP request headers.
This scope preserves the body as a single value; it does not split parts,
validate multipart completeness or reconstruct a missing ending.

Rule proposals must use structure shared across the selected samples, not a
specific boundary's random suffix or the repeated characters of one body.
Unknown structure remains unclassified or falls back to the baseline rather
than using an unconditional match. Rule generation and extraction do not decide
whether the request is malicious or whether the device truncated it.

Internal payload-normalization-v1 distinguishes extracted, absent,
not_collected, needs_confirmation and extraction_failed. Not finding a field
does not establish that it was not collected or that extraction failed.
Repeated header/query entries and original values remain intact. Header values
retain per-name order; original cross-name ordering is available in raw source,
not promised by the normalized header map.

Public API v3 fields stay unchanged. The existing parser engine enum additionally
admits vendor-payload-v3 and vendor-payload-v4; public parser metadata still exposes only version ID,
engine ID and content hash. Rules, encrypted options and diagnostic data remain
administrator-only.

## Authoring and validation

The UI starts with log selection, then shows similar logs in editable groups
before extraction settings are generated. Each log can move to a compatible
vendor group using drag and drop or a keyboard-accessible dropdown. The group
board never includes held-out cases. Moving a log invalidates the draft rule
and scope/framing confirmations of both affected groups; unchanged groups and
original payloads remain intact. The Create parser action saves group changes
and starts generation with the internal model chosen for that work. Saving
groups alone never calls a model or approves extraction values automatically.

After source selection, choose a validated internal model and use the run
button to confirm the transfer of authoring logs. Later explicit run actions
reuse the choice in that work. Reopening work uses the most recent job's model
if it is still eligible. Model settings can change the next run's choice.
Canceling leaves the source selection saved and the group board available.
Current discovery first groups authoring samples that share a recognizable
capture structure. A bounded selection of ambiguous samples is sent to the
chosen internal model. Samples without a supported grouping stay unclassified.
If regrouping cannot safely replace the entire partition, the existing groups
and their review work remain available. Model suggestions do not approve rules.
Grouping results appear on the board. Successful rule generation leads
directly to the source/extracted-value comparison.
Group membership and names are edited only on the Organize groups screen.
The workspace shows the current state, its reason, and the next concrete action.
The four user-facing stages are log selection, parser generation, parsing
validation and saving. Generation failure, missing human review and an actual
extraction mismatch are separate states. A completed check is not a passed check.
Review extraction shows short scope/framing confirmations beside source and
extracted values. A dialog selects whole groups for validation; failed groups
remain visible with their failure reason and an isolated regeneration action.
The optional Advanced edit dialog contains technical matching/extraction edits,
not mandatory approvals. No separate settings-selection or confirmation-save
screen is needed. Per-log confirmation records only human-reviewed extracted
values with valid source spans; it never infers absent or uncollected fields.

Extraction inspection and the held-out check share one comparison workspace.
"Start parsing validation" opens the explicit lock confirmation, saves the
selected group IDs if needed, and validates using the returned revision. These
remain distinct revision-fenced operations, not a claimed atomic transaction.
Check results appears only after the check; held-out raw stays hidden until
the server locks the rules. Failed groups remain available for new improvement
work without dropping their baseline or cross-format regression checks.
Historical validation URLs remain readable; they do not bypass the lock gate.
Original/reference verdict isolation, internal vLLM authorization,
explicit transmission confirmation, egress checks, call slots and lease/revision
fences remain in force.

The administrator detail response adds a read-only `workflow_summary` derived
from current state, human confirmations, selection and validation hashes. Its
bounded fixed-code blockers point to the relevant group, case and field without
copying raw text or rule strings. Missing reviewed extraction values do not
imply a broken parser. An unqualified held-out case is not presented as a missing
human confirmation. Editing a reviewed value invalidates the comparison; the
user refreshes it without a model call. A faulty locked parser requires a new
improvement draft and fresh held-out families, not editing references to force
a pass. The save endpoint remains authoritative and independently checks all
conditions. Production status is read from the actual active configuration,
separate from saving a test candidate.
For newly created sessions, validation also checks independently recognizable
HTTP fields in the captured text. A disagreement requires explicit review of the
field and never becomes an expected value automatically. Once a candidate is
saved, the official Test form opens with that parser selected and waits for the
user to select the approved evaluation dataset and start the Test.

Test-only saving checks the selected rules against the authoring logs and
requires a source-reviewed example for each rule. The author's confirmed
collection scope and framing, source positions and baseline regression checks
still apply. Separate validation uses logs held out at selection and is
required for Production Review. A published parser version falls back to its
pinned common parser for an unmatched, unqualified or ambiguous input.

The work list retains its lightweight catalog query. Records lacking a current
task summary direct the user to details instead of inferring completion from
legacy row status. Reading task summaries never generates rules or reruns the
parser, and requires no new database table or migration.

Authoring-only local preview does not expose held-out source. It distinguishes
proposed rules, actual selection and fallback, with independent format,
extraction, recognition and source-position diagnostics. Independent extraction
inspection is not runtime eligibility. Viewing records never calls a model.
The UI places preview before held-out validation. The validation endpoint can
also perform those authoring checks directly; it never skips qualification or
human scope/framing confirmation gates.

Earlier model-only requests froze `rule_contract_version=5`, or 6 when automatic
regrouping was enabled. Contracts 3 through 8 and older jobs without this field
retain their previous instructions, qualification and execution behavior;
unknown contract versions fail closed. The runtime engine, rule schema and
historical artifact hashes are unchanged.

Contract 5 sends bounded per-sample correction feedback rather than only a
deduplicated list of group-level errors. Condition positions and match coverage
explain which predicates did not match. Per-sample match, extraction,
recognition and source-check results distinguish an incorrect identification
condition from an extracted region that does not qualify for the declared
scope. Only fixed codes, booleans, bounded counters and request-local sample
aliases enter this feedback. Source values remain in the original approved
model input and encrypted history, never in plaintext job metadata.

The original all-authoring-samples qualification remains mandatory. A failed
sample is not dropped, a failed rule is not marked successful, and a partial
generation result does not become a partly qualified rule. Code/regex hints
are still proposals, not human approval. Group-level stop reasons distinguish
an exhausted correction opportunity from a non-repairable execution failure.
This does not guarantee a real-model success rate; actual model quality and
operational log coverage need separate verification.

The existing call budget remains one initial request per group plus two
correction calls shared by the job. Per-group correction guarantees are not
introduced here. Later groups can therefore exhaust their correction
opportunity after an unsuccessful initial proposal, even when their own rule
has not yet been corrected. The recorded stop reason distinguishes that case
from repeated unsuccessful correction attempts.

### Automatic regrouping and live authoring checks

The optional `auto_regroup_failed` authoring request originally introduced
contract 6. The following single-round policy describes frozen contracts through
9. New generation uses [contract 11](parser_generation_schema.md), retaining
the [contract 10 iteration policy](parser_iterative_authoring.md); existing
queued contracts are not upgraded. The creation screen explains the
additional work before the user confirms transmission to the approved internal
model. Automatic work has one regrouping round, at most five new groups, and
at most eight additional reserved model calls. Reservations are cumulative,
including worker recovery; splitting never resets the budget.

Only frozen authoring inputs participate. The worker retains the complete
per-input qualification partition, rather than using the eight diagnostic
examples as the complete failure list. Schema, refusal and transport errors do
not by themselves justify splitting a group. Structural differences guide
regrouping; varying request paths or body values alone do not create new
formats. An unchanged partition stops automatic regrouping. Group limits and
vendor separation remain mandatory.

Unaffected groups are preserved. Remaining inputs of a split parent must all
pass the retained draft's checks. New child rules must pass all their own
inputs. Changes are applied as one revision with encrypted lineage and the
previous groups preserved in history. Scope/framing confirmations are cleared
for changed groups, and new automatic membership is not attributed to a human
review. Reviewed selection and validation are invalidated. Existing-rule
replacement targets are never duplicated; an entirely failed replacement
parent is retained when an unambiguous successor cannot be established.

The audited administrator jobs response can project bounded authoring progress
from encrypted results: current phase and attempt, checked/passed/failed counts,
and per-input structural check status. Raw payloads, extracted values, rule
strings and model text are excluded. Hidden holdout cases never appear here.
Progress is revision-fenced, stored in batches and read through existing
visibility-aware polling, approximately every 2.5 seconds. The UI updates the
progress data without remounting readers or resetting the selected input and
scroll. Model waiting is not reported as completed code inspection, and a new
attempt has its own counters.

These are authoring qualification results, not human-verified parsing accuracy
or a passed official evaluation. Human scope/framing review, heldout locking
and expected-value review, candidate saving, official Ground Truth evaluation
and Production Review remain separate. No DB migration, new runtime dependency
or public API v3 change is required.

### Code-first HTTP drafts

Contract 7 introduced code-first v2 rule-generation requests. Contract 8 retains
`code_first_policy.version=parser-http-code-first-v1`, whether automatic
regrouping is enabled or disabled. Format grouping remains contract 5. Model
call limits are unchanged: group count plus two shared corrections, with at
most eight additional calls when automatic regrouping is enabled. The approved
internal profile and an explicit run action remain required for possible
model fallback. Model context limits are checked before reserving or sending
the fallback call, rather than blocking a fully local draft at admission. The
frozen authoring sample-count and storage-size limits remain in force; an
oversized unsupported group stops without silently shrinking its inputs.

The server first observes every authoring input and builds a bounded draft for
an unambiguous regular HTTP capture. It supports a whole raw request or one
common JSON-string pointer, including a root JSON string. Actual CRLF/LF and
recognized stored head separators are distinguished explicitly. Matching uses
request syntax or the JSON pointer, never a sample's changing path, source IP,
header value or request body. Body-only declarations are not reinterpreted as
HTTP, and arbitrary HTTP-looking body text does not establish a request.

The complete candidate must pass the existing rule schema and every input's
matching, extraction, HTTP recognition and original-source mapping checks.
Incomplete observations, competing request locations, mixed layouts and any
failed input prevent code adoption for that group. Original inputs remain
intact and the existing model path handles unsupported groups. Optional hints
are not treated as complete coverage, and the compiler does not accept only a
passing subset or silently infer a missing field.

A successful code draft reserves no model call. Its source is recorded as code
in encrypted work history and live progress, without fabricated model attempt,
usage or provider output. Changing scope/framing does not inherit an earlier
human confirmation. Code qualification never approves scope, framing, expected
values or Production; the same independent validation and promotion path is
required. This change concerns authoring only and does not rewrite a deployed
parser or an old analysis snapshot.

Per-input progress also carries bounded fixed matching, extraction and
recognition codes plus allowlisted structural warnings. The UI explains these
in plain text, including stored line breaks not interpreted, missing request
version/boundary and mismatched selection conditions. Missing fields in older
history remain unrecorded, not reconstructed. Raw values, predicates, free-form
exceptions and model text are never included in these progress diagnostics.

### Match-condition semantics in new authoring

Contract 8 introduced `rule_contract_version=8` and
`match_semantics_policy.version=parser-match-semantics-v1`. Earlier jobs through
contract 7 retain their exact instructions and checks; grouping remains contract
5. This is an authoring contract, not a rule-schema or runtime-engine change.

The instructions state that `all` means one log must satisfy every condition
simultaneously. It does not list a separate alternative for each sample. HTTP
captures with different methods, such as GET and POST, can share one collection
format. A model should identify their common HTTP structure or JSON wrapper,
rather than fix a separate method-specific prefix for each sample.

After schema validation, code checks literal `starts_with` predicates in `all`.
Two prefixes can coexist only when one is a prefix of the other. Contradictory
prefixes produce `parser_match_conditions_contradictory`, stage
`rule_validation`, and the fixed issue `match.all` before any sample is claimed
to have failed parsing. Case, whitespace and Unicode remain exact. Duplicate or
nested prefixes, `any`, and unrelated predicate types are not reinterpreted.

The rejected proposal and fixed error enter the existing bounded correction
feedback. The server never changes `all` into `any`, removes conditions, or
weakens a rule automatically. Successful proposals still need the complete
authoring-source checks, independent held-out checks, human confirmations and
official Production approval. Shared correction and model-call limits are
unchanged; this check does not introduce another model pass.

### Targeted correction and explicit partial HTTP in contract 9

Contract 9 generation freezes the unchanged match-semantics policy, plus
`match_repair_policy.version=parser-match-repair-v1` and
`code_first_policy.version=parser-http-code-first-v2`. Jobs through contract 8
retain their exact compiler and correction behavior. No runtime engine,
public result schema, database migration or model-output DSL changes here.

Only groups already declared `http_partial` use the extended local compiler.
Every authoring input must expose one unambiguous source-mapped request method,
target and HTTP version, and pass the existing v4 matching, extraction,
partial recognition and source checks. A missing final header boundary does
not disqualify that declared partial capture. The warning and unknown field
states remain visible; missing headers or body are not invented or marked
absent. Full-request groups keep the earlier strict compiler. Body-only input
is not promoted to HTTP and a full-request declaration is not downgraded.
Versionless lines, ambiguous/mixed locations and unsupported observations still
fall back with all original inputs. In particular, a sparse `#015#012` capture
with one unterminated header may not establish a layout in the unchanged
observer, whereas a sufficiently observed stored layout can qualify. No new
separator inference or core-reader rewrite is introduced.

After a literal-prefix contradiction, the next bounded correction receives
the actual zero-based conflicting condition indexes, a fixed explanation,
the fields to preserve and, when available, a common HTTP matching candidate
checked against every original. That candidate is labeled `matching_only`;
it does not assert whole-rule qualification or human approval. The retry uses
short dedicated instructions instead of repeating the full authoring guide.
Only this matching edit is accepted: the server preserves the previous extract,
capture, content scope and framing, and subjects the composed rule to the same
whole-input/source checks. It never changes `all` to `any` or silently removes
conditions. The actual model proposal and the server-preserved fields remain
separate in encrypted attempt history, not ordinary metadata.

The local repair plan is encrypted and checked by policy, previous-proposal
hash, input membership and plan hash before reuse. Resuming that checkpoint
does not repeat local observations or consume another shared correction slot.
Code checks reserve no model call; existing provider-call and shared correction
limits remain unchanged. Real-model correction quality and operational format
coverage still require separate verification.

Before grouping and rule generation, bounded code and fixed HTTP regular
expressions inspect the already-admitted authoring samples. They distinguish
actual CRLF/LF, literal `\r\n`/`\n`, `#015#012`, `#012` and exact `/@/` framing,
including surrounding spaces such as ` /@/ `. Actual HTTP lines take precedence
over lookalike body text. Whitespace is preserved, not trimmed, and unsupported
control-character framing is not suggested. These observations are candidates,
never proof of framing, collection scope or approval.

`format_observations.request_candidates` supplies request-local case IDs,
method, request target, path, HTTP version and header name/value candidates with
original Unicode character spans. JSON string values are explicitly identified
as decoded representations; their spans still point to the original JSON
tokens. Custom headers and duplicates retain source order. Multipart part
headers and header-looking body lines are not promoted to HTTP headers. An
unobserved HTTP version or body boundary is not invented.

Code candidates contain unmasked request data and may only enter the existing
encrypted request/response history and the same authorized internal model
input. They must never enter plaintext diagnostics, logs or metrics. The
content-free layout hints remain separately bounded at 4 KiB; the combined
optional pre-analysis block is at most 12 KiB, 16 candidates and 12 headers per
candidate. Values over 512 characters are explicitly omitted, never truncated
into a new value. Limits, coverage and omissions are indicated. Context-budget
fallback can omit the optional block, never the original selected samples.
Only authoring inputs are inspected; held-out inputs and reference verdicts do
not enter this stage. New candidates do not approve an extraction answer or
generate executable code and do not add model calls to ordinary analysis.

The model compares the observations with the original samples and proposes a
declarative rule. The unchanged code-based reader then checks that proposal.
The schema also allows other exact literal tokens proposed by the model.
The UI displays the proposed separator and end marker beside the raw source,
including quoted whitespace/backslashes, with confirmed/draft state. Rule
execution still requires human scope/framing confirmation, held-out checks and
the existing official evaluation and Production Review path.

Complete group proposals and failures are encrypted, not written into plaintext
job metadata. Successful draft progress is not a qualified candidate.
Held-out source opens only when rules lock. Subsequent rule edits/generation
are rejected. Only human-confirmed expected values enter parsing comparisons;
body-only rules require body expectations, not invented method/URI values.

Candidate saving does not activate Production. Existing approved Ground Truth
official tests, Production Review and explicit administrator promotion remain
required. A legacy global comparison review cannot replace generated-rule
qualification. Parsing answers are not WAF verdict Ground Truth.

### Selected formats and partial completion

V2 sessions may explicitly select prepared format groups rather than wait for
every group to generate successfully. Selection applies to complete groups,
never to only the successful samples within a failed group. A prepared draft
still needs scope/framing confirmation, authoring qualification and confirmed
held-out extraction values before candidate saving. Existing baseline rules
are retained; only explicitly targeted rule revisions may replace them.

Every frozen sample remains in the comparison, including excluded and
unclassified formats. The selected scope must have no confirmed-field mismatch;
all samples retain baseline-match regression and source-position checks.
Selected rules must not match an excluded authoring format, even if combined
ambiguity would otherwise hide that match behind fallback. Excluded cases whose
extracted values remain unchanged are counted as unimproved/baseline preserved,
not removed from coverage. Unconfirmed fields do not establish extraction
accuracy. Overall `field_*` counts cover every sample; `selected_field_*`,
`selected_authoring` and `selected_holdout` describe the scope being qualified.

Changing selection invalidates preview and validation. The selected IDs,
expectations, baseline hash and both rebuilt/stored bundle hashes are checked
again on save. After held-out source opens, rules and selection remain locked.
Without an explicit selection, the historical all-format validation contract
is unchanged. V1 sessions do not accept selection.

### Continuing failed formats

An improvement creates a new v2 session; it never unlocks or edits the original.
The parent's saved candidate, when present, becomes the new baseline so its
successful rules are retained. Otherwise the parent's baseline is reused.
Supplying a different baseline is rejected. Parent revision and active-job
checks prevent stale or in-progress work from being copied.

Every frozen sample family from the parent and all linked improvement ancestors
is reserved in the encrypted input document, including a parent's still-hidden
holdout. The parent may reveal that holdout after the child is created, so
checking only current exposure would allow cross-workbench leakage. Reserved
families can be authoring input in the new work but cannot become a new holdout.
At least one family not frozen in that lineage must supply held-out samples; otherwise
creation fails with `parser_improvement_fresh_holdout_required`. The frozen
family split is a leakage safeguard, not proof of independent real-world
quality. The original job, failures and validated candidate remain preserved.

## Administrator API additions

The existing /api/v1/admin/parser-workbench namespace keeps its administrator,
audit and no-store requirements.

- Create with workbench_version=2; omission retains the v1 session contract.
- New v2 work may opt in to `allow_authoring_only` when the chosen logs belong
  to one family. Those logs remain in authoring, with zero separate validation
  cases. The parser can be saved for testing after source review.
- Add `view=summary` to v2 session reads, creation and session mutations for
  progress, group membership and case metadata. The application requests one
  case at a time via `GET sessions/{id}/cases/{case_id}?expected_revision=N`.
  The case read is audited and requires the current revision. Holdout content
  becomes available only after the candidate rules are locked for validation.
- GET catalog includes the versioned normalization_contract.
- POST sessions/{id}/preview accepts expected_revision and performs only local
  authoring-input inspection, without model calls or held-out source exposure.
- GET rules/{version_id}/{rule_id} records audited access to the full saved rule.
- V2 group confirmation accepts explicit unclassified_case_ids and independent
  scope/framing confirmations. Changing group membership clears confirmations;
  save the new membership before confirming its scope again.
  Editing another group preserves server-owned generation progress for exact
  unchanged declarations. An omitted, previously rejected proposal may be
  retained only with its failed status; it never becomes a prepared rule.
  Changes to the rule, scope, framing, confirmations, vendor, membership or
  target do not inherit that old generation progress.
- POST sessions/{id}/groups/{group_id}/confirmation accepts expected_revision
  plus required strict boolean scope and framing. It reviews only that exact
  saved declaration, without replacing group membership, rule definitions,
  generation progress, other approvals or the selected groups. An actual
  approval change clears preview and validation; submitting the same approval
  is a no-op. The response is the usual session detail, and local preview can
  be requested with its returned revision. Missing/unprepared groups, v1
  sessions, active jobs, stale revisions and locked rules are rejected. This
  human action never confirms expected extraction values, calls a model,
  opens held-out source or applies to Production.
- Generation optionally accepts group_ids to retry only selected formats.
- POST sessions/{id}/selection accepts expected_revision and nonempty,
  duplicate-free selected_group_ids for prepared groups. Unknown or failed
  groups, active jobs, stale revisions and locked rules are rejected.
- POST sessions/{id}/save-candidate accepts `review_scope=authoring` in the
  JSON body for v2 test-only saving. Separate validation is the default scope.
  The authoring check skips sealed logs and preserves their locked or unlocked
  state. The workflow distinguishes test-only saving from Production review.
- V2 detail adds selected_group_ids (null means the historical all-format
  contract), selection_summary and generation_summary. Generation outcomes are
  all, partial, none or pending; a failed low-level job is not rewritten as a
  completed job merely because other groups produced drafts.
- Creating an improvement supplies improvement_from_session_id and
  improvement_parent_revision together with workbench_version=2 and the new
  source selection. The response's improvement_context exposes only parent
  identities and counts, never the encrypted family-exclusion list.
- V2 expectations add uncollected, restricted to confirmed body-only scope for
  non-body fields. This never means a merely missing field.

## Storage and verification

Existing encrypted workbench/job/state tables are reused. No new DB migration
or runtime package is required. For an immutable dataset version the workbench
and model requests keep the selected item references and payload digests. Raw
payloads are read from the original encrypted dataset item when needed. Sources
without immutable revisions continue to use the encrypted snapshot required
for repeatable work. Historical v1 workbench sessions and jobs retain their
original contract. New UI sessions explicitly request v2.

Synthetic tests and mocked model calls verify structural behavior and lifecycle,
not real model generation success, vendor coverage, verdict quality or GPU
performance. Actual operational-data and paid-model calls require separate
authorization.

The authoring screen follows log selection, group review, extraction review,
then validation and saving.
Raw input stays beside a field/value/status table; large selected values have
their own detail inside the same pane. Raw input and extracted values are displayed in full in
independent scroll areas; expected values are edited in a scrollable text area.
Literal search and server-verified source highlights use Unicode code-point
positions. Field selection and search scroll only their source pane; unchanged
refreshes preserve reading positions. Display never changes the frozen payload
or source positions. Technical job/rule records use the same typed
Tree / JSON / Raw inspector as execution results. Stored JSON strings retain
their exact text; decoded API objects are identified as a JSON rendering.
Choose the source and logs together. Group review has its own URL. Model
selection and transfer consent, validation group selection, source review,
expected-value edits and candidate naming are inline. The work tools open
technical records and rule editing. Editing keeps the current log and field
selected until saved or canceled.
Changing a declaration invalidates its human approval and the check. Unchanged
groups retain their generation metadata, including rejected proposals that
remain failed, not eligible rules. Refreshes retain the selected case and field;
stale technical drafts cannot overwrite newer saved revisions.

Run `node scripts/parser-simple-flow-smoke.mjs` from frontend with the existing
development browser for the current creation flow, source links, partial
generation, explicit confirmations, held-out locking, checks and candidate
saving. It uses synthetic API fixtures only and does not contact a service,
model or operational DB. Earlier parser-workbench browser scripts preserve
historical screen assumptions and are not the verification command for this UI.
