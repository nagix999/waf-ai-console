"""Optional authoring-only observations, never rules or runtime selection.

Only the current group's already-admitted authoring payloads enter this helper.
It reuses the pinned JSON reader, does not infer stable values from examples,
and returns no request text. JSON paths remain untrusted, in-memory input to
the same approved model; they must never enter plaintext job diagnostics.
"""
from collections import Counter
import json

from .parser_engine_v1 import _REQUEST, _capture_line_endings
from .parser_rule_engine import MAX_SOURCE_BYTES, ParserRuleError, _Budget, _Context

MAX_SAMPLES = 100
MAX_PATHS = 8
MAX_STRING_CHECKS = 32
MAX_GUIDANCE_BYTES = 4096


def _request_mode(text):
    mode = _capture_line_endings(text)
    delimiter = {"actual": "\n", "escaped_crlf": "\\r\\n", "escaped_lf": "\\n"}[mode]
    first = text.split(delimiter, 1)[0].removesuffix("\r")
    match = _REQUEST.fullmatch(first)
    if match is None:
        return None
    method, target = match.group(1), match.group(3)
    if (target.startswith(("/", "http://", "https://"))
            or method == "OPTIONS" and target == "*" or method == "CONNECT" and ":" in target):
        return mode
    return None


def _pointer(path):
    if len(path) > 16:
        return None
    pointer = "/" + "/".join(part.replace("~", "~0").replace("/", "~1") for part in path) if path else ""
    return pointer if len(pointer) <= 512 else None


def authoring_structure_hints(samples):
    """Describe bounded observations without assuming a group is homogeneous.

    No literal-prefix, scalar-value, method or URI predicate is inferred. An
    observed JSON path is only an example for the model to consider, not an
    extractor qualified on unseen data or an automatically selected rule.
    """
    if not isinstance(samples, list) or not 1 <= len(samples) <= MAX_SAMPLES:
        return None
    budget, inspected, json_count = _Budget(), 0, 0
    raw_modes, paths, truncated = Counter(), {}, False
    for sample in samples:
        try:
            budget.check()
            raw = sample["raw_payload"]
            if not isinstance(raw, str) or len(raw) > MAX_SOURCE_BYTES or len(raw.encode("utf-8")) > MAX_SOURCE_BYTES:
                return None
            mode = _request_mode(raw)
            if mode is not None:
                raw_modes[mode] += 1
                inspected += 1
                continue
            try:
                document = _Context(raw, budget).json()
            except ParserRuleError as error:
                if error.code == "parser_rule_time_limit":
                    raise
                inspected += 1
                continue
            local_paths = []
            # A capped traversal avoids scanning arbitrary JSON string values.
            for index, (path, extracted) in enumerate(document.strings.items()):
                budget.check()
                if index >= MAX_STRING_CHECKS:
                    truncated = True
                    break
                pointer = _pointer(path)
                mode = _request_mode(extracted.text) if pointer is not None else None
                if mode is not None:
                    local_paths.append((pointer, mode))
            # Do not count a sample whose inspection was interrupted by time.
            json_count += 1
            for pointer, mode in local_paths:
                if pointer not in paths and len(paths) >= MAX_PATHS:
                    truncated = True
                    continue
                paths.setdefault(pointer, Counter())[mode] += 1
            inspected += 1
        except ParserRuleError:
            truncated = True
            break
        except (KeyError, TypeError, ValueError, UnicodeError):
            return None
    value = {
        "version": "parser-authoring-structure-v1", "sample_count": len(samples),
        "inspected_sample_count": inspected, "truncated": truncated or inspected < len(samples),
        "raw_http_line_endings": dict(raw_modes), "json_document_count": json_count,
        "json_request_paths": [
            {"json_pointer": pointer, "observed_sample_count": sum(modes.values()),
             "line_endings": dict(modes),
             "match_example": {"all": [{"kind": "json_string_exists", "json_pointer": pointer}]},
             "extract_example": {"kind": "json_string", "json_pointer": pointer}}
            for pointer, modes in paths.items()
        ],
    }
    while len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_GUIDANCE_BYTES:
        value["json_request_paths"].pop()
        value["truncated"] = True
    return value


def authoring_layout_hints(samples):
    """Bounded authoring hints, not approved framing or runtime detection.

    Known capture tokens help small models notice serialized structure. Other
    literal separators remain expressible by the rule schema and can be found
    by the model itself. Never echo request values or inspect held-out inputs.
    """
    value = authoring_structure_hints(samples)
    if value is None:
        return None
    value = {**value, "version": "parser-authoring-structure-v2"}
    budget, observations = _Budget(), {}

    def inspect(text, pointer):
        budget.check()
        separator = None
        if _request_mode(text) is None:
            for token in ("#015#012", "#012", "/@/"):
                first, found, _ = text.partition(token)
                if found and len(first) <= 8192 and _request_mode(first) is not None:
                    separator = token
                    break
        terminal = "/@/" if text.endswith("/@/") else None
        if separator is None and terminal is None:
            return
        key = (pointer, separator, terminal)
        if key not in observations and len(observations) >= MAX_PATHS:
            value["truncated"] = True
            return
        observations[key] = observations.get(key, 0) + 1

    try:
        for sample in samples:
            raw = sample["raw_payload"]
            inspect(raw, None)
            try:
                document = _Context(raw, budget).json()
            except ParserRuleError as error:
                if error.code == "parser_rule_time_limit":
                    raise
                continue
            for index, (path, extracted) in enumerate(document.strings.items()):
                budget.check()
                if index >= MAX_STRING_CHECKS:
                    value["truncated"] = True
                    break
                pointer = _pointer(path)
                if pointer is not None:
                    inspect(extracted.text, pointer)
    except ParserRuleError:
        value["truncated"] = True
    value["collection_layouts"] = [
        {"json_pointer": pointer, "line_separator": separator, "terminal_marker": terminal,
         "observed_sample_count": count, "requires_confirmation": True}
        for (pointer, separator, terminal), count in observations.items()
    ]
    while len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_GUIDANCE_BYTES:
        if value["collection_layouts"]:
            value["collection_layouts"].pop()
        elif value["json_request_paths"]:
            value["json_request_paths"].pop()
        else:
            return None
        value["truncated"] = True
    return value


def authoring_header_layout_hints(samples):
    """Observe exact header layouts for the new authoring contract only.

    Actual line breaks take precedence over literal tokens in body values.
    Literal candidates must also describe a recognizable HTTP head using the
    unchanged runtime reader. This is evidence for a draft, never a confirmed
    separator, expected extraction, approved rule or runtime selection.
    """
    from pydantic import ValidationError

    from ..parser_rule_schemas_v3 import CaptureLayout
    from .parser_rule_engine_v4 import _head_boundaries

    value = authoring_structure_hints(samples)
    if value is None:
        return None
    value = {**value, "version": "parser-authoring-structure-v3"}
    budget, observations = _Budget(), {}

    def inspect(text, pointer):
        budget.check()
        separator = None
        actual_head = "\n" in text and _request_mode(text) == "actual"
        if not actual_head:
            candidates = []
            for token in ("\\r\\n", "\\n", "#015#012", "#012", "/@/"):
                budget.check()
                position = text.find(token, 0, 8192)
                if position < 0:
                    continue
                candidates.append(token)
                # Spaces adjoining a serialized boundary are part of the
                # observed token, not a reason to trim every header or value.
                # Only fixed known tokens and horizontal whitespace can enter
                # this hint; no request value is copied to the output.
                for _ in range(MAX_STRING_CHECKS):
                    budget.check()
                    prefix = text[:position]
                    request = prefix.rstrip(" \t")
                    if _request_mode(request) is not None:
                        end = position + len(token)
                        while end < len(text) and text[end] in " \t" and end - len(request) < 64:
                            end += 1
                        padded = text[len(request):end]
                        if len(padded) <= 64 and padded != token:
                            candidates.append(padded)
                    position = text.find(token, position + len(token), 8192)
                    if position < 0:
                        break
            qualified = []
            for candidate in dict.fromkeys(candidates):
                budget.check()
                try:
                    CaptureLayout(kind="capture_layout", line_separator=candidate)
                except ValidationError:
                    continue
                try:
                    if len(_head_boundaries(text, candidate, "http_partial", budget)) >= 2:
                        qualified.append(candidate)
                except ParserRuleError as error:
                    if error.code == "parser_rule_time_limit":
                        raise
            if len(qualified) == 1:
                separator = qualified[0]
            elif len(qualified) > 1:
                # Differing interpretations are for human/model inspection,
                # not an automatic best-effort choice by this optional hint.
                return
        terminal = "/@/" if text.endswith("/@/") else None
        if separator is not None and "/@/" in separator and text.endswith(separator):
            terminal = separator
        if not actual_head and separator is None and terminal is None:
            return
        if separator is not None or terminal is not None:
            try:
                CaptureLayout(kind="capture_layout", line_separator=separator, terminal_marker=terminal)
            except ValidationError:
                # A supported, observed head separator remains useful even
                # when an overlapping suffix cannot be expressed together.
                # Do not approve or strip that suffix; leave it in the source.
                if separator is None:
                    return
                terminal = None
        key = (pointer, separator, terminal)
        if key not in observations and len(observations) >= MAX_PATHS:
            value["truncated"] = True
            return
        observations[key] = observations.get(key, 0) + 1

    try:
        for sample in samples:
            budget.check()
            raw = sample["raw_payload"]
            if not isinstance(raw, str) or len(raw) > MAX_SOURCE_BYTES or len(raw.encode("utf-8")) > MAX_SOURCE_BYTES:
                return None
            inspect(raw, None)
            try:
                document = _Context(raw, budget).json()
            except ParserRuleError as error:
                if error.code == "parser_rule_time_limit":
                    raise
                continue
            for index, (path, extracted) in enumerate(document.strings.items()):
                budget.check()
                if index >= MAX_STRING_CHECKS:
                    value["truncated"] = True
                    break
                pointer = _pointer(path)
                if pointer is not None:
                    inspect(extracted.text, pointer)
    except ParserRuleError:
        value["truncated"] = True
    except (KeyError, TypeError, ValueError, UnicodeError):
        return None
    value["collection_layouts"] = [
        {"json_pointer": pointer, "line_separator": separator, "terminal_marker": terminal,
         "observed_sample_count": count, "requires_confirmation": True}
        for (pointer, separator, terminal), count in observations.items()
    ]
    while len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > MAX_GUIDANCE_BYTES:
        if value["collection_layouts"]:
            value["collection_layouts"].pop()
        elif value["json_request_paths"]:
            value["json_request_paths"].pop()
        else:
            return None
        value["truncated"] = True
    return value
