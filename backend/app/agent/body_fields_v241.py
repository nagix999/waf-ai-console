"""Recognize bounded body structures and keep offsets into the captured text."""

from dataclasses import dataclass
import re
from typing import Literal

from .source_blocks import MAX_BLOCK_CHARS


MAX_BODY_CHARS = 65_536
MAX_FIELDS = 512
MAX_JSON_DEPTH = 32

Span = tuple[int, int]
_SPACE = " \t\r\n"
_STRING_EDGE = re.compile(r'["\\\x00-\x1f]')
_HEX = frozenset("0123456789abcdefABCDEF")
_NUMBER = re.compile(r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?")
_PARTIAL_NUMBER = re.compile(r"(?:-|-?(?:0|[1-9][0-9]*)\.|-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?[eE][+-]?)")
_FORM_INVALID = re.compile(r"[\x00-\x1f\x7f]|%(?![0-9a-fA-F]{2})")
_FORM_KEY = re.compile(r"[\w.~+*%\[\]-]+")
_JSON_TYPE = re.compile(r"application/(?:json|[a-z0-9!#$%&'*+.^_`|~-]+\+json)")
_AMBIGUOUS_HEAD = {"header_line_not_recognized", "capture_line_endings_ambiguous", "headers_terminator_missing"}


@dataclass(frozen=True, slots=True)
class BodyLayout:
    format: Literal["json", "form"]
    body_span: Span
    fields: tuple[Span, ...]
    # Completeness of the observed syntax does not establish capture completeness.
    complete: bool


class _Invalid(Exception):
    pass


class _Incomplete(Exception):
    pass


def _single_span(value, limit: int) -> Span | None:
    if not isinstance(value, (list, tuple)) or len(value) != 1:
        return None
    pair = value[0]
    if not isinstance(pair, (list, tuple)) or len(pair) != 2:
        return None
    start, end = pair
    if type(start) is int and type(end) is int and 0 <= start < end <= limit:
        return start, end
    return None


def _header(raw: str, headers: dict, spans: dict, name: str, envelope: Span | None) -> str | None:
    key = "headers." + name
    if name not in headers and key not in spans:
        return None
    if envelope is None:
        raise _Invalid
    values = headers.get(name)
    span = _single_span(spans.get(key), envelope[1])
    if not isinstance(values, (list, tuple)) or len(values) != 1 or span is None or span[0] < envelope[0]:
        raise _Invalid
    start, end = span
    if end - start > 1024:
        raise _Invalid
    raw_name, colon, raw_value = raw[start:end].partition(":")
    value = raw_value.strip(" \t")
    if not colon or raw_name.lower() != name or value != values[0]:
        raise _Invalid
    return value


class _JsonFields:
    def __init__(self, text: str):
        self.text = text
        self.position = 0
        self.count = 0
        self.confirmed: list[Span] = []

    def _space(self):
        while self.position < len(self.text) and self.text[self.position] in _SPACE:
            self.position += 1

    def _peek(self):
        self._space()
        if self.position == len(self.text):
            raise _Incomplete
        return self.text[self.position]

    def _string(self):
        position = self.position + 1
        while match := _STRING_EDGE.search(self.text, position):
            position = match.end()
            if match[0] == '"':
                self.position = position
                return
            if match[0] != "\\":
                raise _Invalid
            if position == len(self.text):
                break
            escape = self.text[position]
            position += 1
            if escape == "u":
                digits = self.text[position : position + 4]
                if any(digit not in _HEX for digit in digits):
                    raise _Invalid
                if len(digits) < 4:
                    break
                position += 4
            elif escape not in '"\\/bfnrt':
                raise _Invalid
        raise _Incomplete

    def _value(self, depth: int) -> list[Span]:
        token = self._peek()
        if token in "{[":
            return self._container(token, depth)
        if token == '"':
            self._string()
            return []
        literal = {"t": "true", "f": "false", "n": "null"}.get(token)
        if literal:
            if self.text.startswith(literal, self.position):
                self.position += len(literal)
                return []
            if literal.startswith(self.text[self.position:]):
                raise _Incomplete
            raise _Invalid
        if _PARTIAL_NUMBER.fullmatch(self.text, self.position):
            raise _Incomplete
        number = _NUMBER.match(self.text, self.position)
        if number is None:
            raise _Invalid
        self.position = number.end()
        return []

    def _container(self, opening: str, depth: int) -> list[Span]:
        if depth >= MAX_JSON_DEPTH:
            raise _Invalid
        closing = "}" if opening == "{" else "]"
        fields = self.confirmed if depth == 0 else []
        self.position += 1
        if self._peek() == closing:
            self.position += 1
            return fields
        while True:
            token = self._peek()
            self.count += 1
            if self.count > MAX_FIELDS:
                raise _Invalid
            start = self.position
            if opening == "{":
                if token != '"':
                    raise _Invalid
                self._string()
                if self._peek() != ":":
                    raise _Invalid
                self.position += 1
            nested = self._value(depth + 1)
            end = self.position
            separator = self._peek()
            if separator not in (",", closing):
                raise _Invalid
            # Confirm the boundary before exposing a field. A scalar at the end
            # of an unfinished capture can still be part of a longer value.
            if nested and end - start > MAX_BLOCK_CHARS:
                fields.extend(nested)
            else:
                fields.append((start, end))
            self.position += 1
            if separator == closing:
                return fields

    def parse(self, *, allow_prefix: bool) -> tuple[list[Span], bool]:
        opening = self._peek()
        if opening not in "{[":
            raise _Invalid
        try:
            self._container(opening, 0)
        except _Incomplete:
            if allow_prefix and self.confirmed:
                return self.confirmed, False
            raise
        self._space()
        if self.position != len(self.text):
            raise _Invalid
        return self.confirmed, True


def _form_fields(text: str, *, short_capture: bool) -> list[Span]:
    fields = []
    start = 0
    while start < len(text):
        separator = text.find("&", start)
        if separator < 0 and short_capture:
            break
        end = len(text) if separator < 0 else separator
        key_end = text.find("=", start, end)
        if (key_end < 0 or not _FORM_KEY.fullmatch(text, start, key_end)
                or _FORM_INVALID.search(text, start, end) or len(fields) == MAX_FIELDS):
            raise _Invalid
        fields.append((start, end))
        start = end + 1
    if text.endswith("&") and not short_capture:
        raise _Invalid
    return fields


def body_layout(raw: str, parsed: dict | None) -> BodyLayout | None:
    """Return source-coordinate fields when the body structure is unambiguous."""
    parsed = parsed or {}
    spans = parsed.get("raw_source_spans", {})
    headers = parsed.get("headers", {})
    recognized_request = bool(parsed.get("method") or parsed.get("protocol") or spans.get("request_line"))
    extraction = parsed.get("capture_extraction") or {}
    media_type = ""
    short_capture = False
    try:
        if recognized_request:
            body = _single_span(spans.get("body"), len(raw))
            if (body is None or parsed.get("parse_status") == "failed"
                    or _AMBIGUOUS_HEAD.intersection(parsed.get("warnings", ()))):
                return None
            start, end = body
            if end - start > MAX_BODY_CHARS or raw[start:end] != parsed.get("body"):
                return None
            header_span = _single_span(spans.get("headers"), start)
            if _header(raw, headers, spans, "transfer-encoding", header_span) is not None:
                return None
            encoding = _header(raw, headers, spans, "content-encoding", header_span)
            if encoding is not None and encoding.lower() != "identity":
                return None
            content_type = _header(raw, headers, spans, "content-type", header_span)
            if content_type is not None:
                if "," in content_type:
                    return None
                media_type = content_type.partition(";")[0].strip(" \t").lower()
                if not media_type:
                    return None
        else:
            start, end = 0, len(raw)
            body = _single_span(spans.get("body"), end)
            if headers or extraction.get("transformed") or ("body" in spans and body != (start, end)):
                return None
        if not 0 < end - start <= MAX_BODY_CHARS:
            return None
        text = raw[start:end]
        if recognized_request and not extraction.get("transformed"):
            framing = (parsed.get("capture_format") or {}).get("line_endings", "actual")
            if framing == "actual" and text.isascii():
                length = _header(raw, headers, spans, "content-length", header_span)
                if length is not None:
                    if not length.isascii() or not length.isdecimal() or len(length) > 10:
                        return None
                    declared = int(length)
                    if declared < len(text):
                        return None
                    short_capture = declared > len(text)
        if media_type == "application/x-www-form-urlencoded":
            kind = "form"
            fields, complete = _form_fields(text, short_capture=short_capture), not short_capture
        elif not media_type or _JSON_TYPE.fullmatch(media_type):
            kind = "json"
            fields, complete = _JsonFields(text).parse(allow_prefix=bool(media_type))
        else:
            return None
    except (_Incomplete, _Invalid):
        return None
    if kind == "form" and not fields:
        return None
    return BodyLayout(kind, (start, end), tuple((start + left, start + right) for left, right in fields), complete)
