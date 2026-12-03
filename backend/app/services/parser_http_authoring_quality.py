"""Optional HTTP rule checks over original authoring cases and synthetic probes.

This module never changes a rule or normalizes a runtime event. Keep the
observed reads in memory. They may contain unmasked original data.
"""
from dataclasses import dataclass

from . import parser_rule_engine as reader
from .parser_authoring_preanalysis import authoring_preanalysis
from .parser_engine_v1 import DEFAULT_OPTIONS, valid_source_spans
from .parser_http_drafts import MAX_SAMPLES, _VERDICT_FIELDS, _framing
from .parser_http_drafts_v2 import common_http_match_hint
from .parser_rule_engine_v4 import _framed

MATCH_ISSUE = "parser_http_match_too_broad"
FIELD_ISSUE = "parser_http_observed_fields_mismatch"
MAX_PROBE_SHAPES = 16
_FIELDS = (("method", "method"), ("uri", "request_target"), ("protocol", "protocol"),
           ("query", "query"), ("body", "body"))


@dataclass(frozen=True, repr=False)
class _ObservedRead:
    parsed: dict
    separator: str | None
    compare_body: bool


@dataclass(frozen=True, repr=False)
class HttpAuthoringQuality:
    match_hint: dict | None
    _reads: dict[str, _ObservedRead]
    _negative_probes: tuple[str, ...]


def _admitted(samples, group):
    if (not isinstance(group, dict) or group.get("content_scope") not in {"http_request", "http_partial"}
            or not isinstance(samples, list) or not 1 <= len(samples) <= MAX_SAMPLES):
        return False
    vendor, members = group.get("waf_vendor"), group.get("case_ids")
    if not isinstance(vendor, str) or not vendor.strip() or not isinstance(members, list) or len(members) != len(samples):
        return False
    vendor = vendor.strip().casefold()
    case_ids = set()
    for sample in samples:
        if (not isinstance(sample, dict) or sample.get("role", "authoring") != "authoring"
                or sample.get("heldout_hidden") is True or _VERDICT_FIELDS.intersection(sample)
                or not isinstance(sample.get("raw_payload"), str)
                or not isinstance(sample.get("waf_vendor"), str) or sample["waf_vendor"].strip().casefold() != vendor):
            return False
        case_id = sample.get("case_id")
        if not isinstance(case_id, str) or not 1 <= len(case_id) <= 64 or case_id in case_ids:
            return False
        case_ids.add(case_id)
    return True


def _source_observation(sample, group):
    hints = authoring_preanalysis([sample])
    if (hints is None or hints["truncated"] or hints["code_truncated"]
            or hints["code_inspected_sample_count"] != 1 or len(hints["request_candidates"]) != 1):
        return None
    candidate = hints["request_candidates"][0]
    if not candidate["source_spans_verified"]:
        return None
    pointer, separator = candidate["json_pointer"], candidate["line_separator"]
    raw = sample["raw_payload"]
    budget = reader._Budget()
    confirmed = (group.get("format_confirmation") or {}).get("framing") is True
    declared = group.get("framing") or {"kind": "none"}
    if confirmed and declared.get("kind") == "capture_layout" and declared["line_separator"] != separator:
        return None
    framing = _framing(group if confirmed else {}, separator)
    if framing is None:
        return None
    extract = {"kind": "raw_payload"} if pointer is None else {"kind": "json_string", "json_pointer": pointer}
    try:
        extracted = reader._extract(extract, reader._Context(raw, budget))
        framed, _ = _framed(extracted, {"schema_version": "parser-rule-proposal-v3",
            "content_scope": "http_partial", "framing": framing}, budget)
        parsed = reader._parse_extracted(raw, framed, DEFAULT_OPTIONS)
        budget.check()
    except reader.ParserRuleError:
        return None
    if not valid_source_spans(raw, parsed):
        return None
    # A possible end marker has no externally confirmed role yet. Comparing
    # the exact body value in that case could reject a correct interpretation.
    terminal = declared.get("terminal_marker") if declared.get("kind") == "capture_layout" else (
        declared.get("value") if declared.get("kind") == "terminal_marker" else None)
    possible_tail = any(extracted.text.rstrip(" \t").endswith(marker) for marker in ("/@/", terminal) if marker)
    return _ObservedRead(parsed, separator, compare_body=confirmed or not possible_tail)


def _negative_probes(reference_match, reads):
    # The only source-derived parts are bounded HTTP method/version tokens.
    # Targets, header values and surrounding text are always synthetic.
    shapes = dict.fromkeys((item.parsed["method"], item.parsed["protocol"], item.separator) for item in reads.values()
                           if item.parsed.get("method") and item.parsed.get("protocol"))
    budget = reader._Budget()
    result = []
    try:
        for index, (method, protocol, separator) in enumerate(shapes):
            if index >= MAX_PROBE_SHAPES:
                break
            boundary = separator or "\r\n"
            other_boundary = "\r\n" if separator else "#015#012"
            start = f"{method} /sample"
            request_line = f"{start} {protocol}"
            header = "Host: fixture.invalid"
            probes = [method, f"{method} synthetic-text", start, f"{start}{boundary}{header}",
                      f"{request_line}extra{boundary}{header}", f"{request_line}{other_boundary}{header}",
                      f"synthetic-prefix{boundary}{request_line}{boundary}{header}",
                      f"{start}{boundary}{header} {protocol}{boundary}"]
            if "." in protocol:
                probes.append(f"{start} {protocol.replace('.', 'x', 1)}{boundary}{header}")
            for probe in probes:
                if not reader._rule_matches(reference_match, reader._Context(probe, budget)):
                    result.append(probe)
    except reader.ParserRuleError:
        return ()
    return tuple(dict.fromkeys(result))


def build_http_authoring_quality(samples, group):
    """Read the original group independently of the proposed scope and framing."""
    if not _admitted(samples, group):
        return None
    reads = {}
    for sample in samples:
        observation = _source_observation(sample, group)
        if observation is not None:
            reads[sample["case_id"]] = observation
    hint = common_http_match_hint(samples, group)
    match = hint and hint["match"]
    probes = _negative_probes(match, reads) if match and match["all"][0]["kind"] == "regex_match" else ()
    return HttpAuthoringQuality(hint, reads, probes) if hint or reads else None


def check_regex_match_quality(proposal, quality):
    """Check the complete match against synthetic inputs missing the proved shape."""
    if quality is None or not quality._negative_probes:
        return []
    match = proposal["match"]
    if not any(item["kind"] == "regex_match" for item in next(iter(match.values()))):
        return []
    budget = reader._Budget()
    try:
        if any(reader._rule_matches(match, reader._Context(raw, budget)) for raw in quality._negative_probes):
            return [{"field": "match", "type": MATCH_ISSUE}]
    except reader.ParserRuleError:
        # The existing syntax and resource checks report parser errors.
        pass
    return []


def check_http_field_quality(case_id, diagnostic, quality):
    """Compare reliable positive field reads and their exact source locations."""
    actual = diagnostic.get("parsed")
    observed = quality and quality._reads.get(case_id)
    if not observed or not isinstance(actual, dict) or diagnostic.get("source", {}).get("valid") is not True:
        return []
    reference = observed.parsed
    source_spans, actual_spans = reference["raw_source_spans"], actual.get("raw_source_spans") or {}
    issues = []
    for field, span in _FIELDS:
        if (field != "body" or observed.compare_body) and reference.get(field) and source_spans.get(span):
            if actual.get(field) != reference[field] or actual_spans.get(span) != source_spans[span]:
                issues.append({"field": field, "type": FIELD_ISSUE})
    actual_headers = actual.get("headers") or {}
    for name, values in reference["headers"].items():
        span = "headers." + name
        observed_pairs = zip(values, source_spans.get(span, []))
        actual_pairs = zip(actual_headers.get(name, []), actual_spans.get(span, []))
        if not all(pair in actual_pairs for pair in observed_pairs):
            issues.append({"field": "headers", "type": FIELD_ISSUE})
            break
    return issues
