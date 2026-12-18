"""Parser facade. Preserve versioned implementations when adding new engines.

Do not edit parser_engine_v1.py or http_parser.py to implement a new version:
add a new bundled engine and dispatch its explicit ID here instead.
"""
from .parser_engine_v1 import (
    CAPTURE_ENGINE, DEFAULT_OPTIONS, LEGACY_ENGINE, MAX_CAPTURE_CHARS,
    valid_source_spans,
)
from . import parser_engine_v1 as legacy
from . import parser_engine_v2 as current
from . import http_parser_v4 as protocol_reader
from . import http_parser_v5 as serialized_reader
from . import http_parser_v6 as body_reader
from . import http_parser_v7 as envelope_reader

CAPTURE_ENGINE_V2 = current.CAPTURE_ENGINE_V2
PROTOCOL_ENGINE = protocol_reader.HTTP_PARSER_VERSION
SERIALIZED_HTTP_ENGINE = serialized_reader.HTTP_PARSER_VERSION
BODY_AWARE_HTTP_ENGINE = body_reader.HTTP_PARSER_VERSION
ENVELOPE_HTTP_ENGINE = envelope_reader.HTTP_PARSER_VERSION
_HTTP_READERS = {
    PROTOCOL_ENGINE: protocol_reader,
    SERIALIZED_HTTP_ENGINE: serialized_reader,
    BODY_AWARE_HTTP_ENGINE: body_reader,
    ENVELOPE_HTTP_ENGINE: envelope_reader,
}


def validate_options(engine, options):
    if engine in _HTTP_READERS:
        return legacy.validate_options(LEGACY_ENGINE, options)
    return current.validate_options(options) if engine == CAPTURE_ENGINE_V2 else legacy.validate_options(engine, options)


def parse_capture_payload(raw, engine, options, *, waf_vendor=None):
    if engine in _HTTP_READERS:
        validate_options(engine, options)
        return _HTTP_READERS[engine].parse_http_payload(raw)
    if engine == CAPTURE_ENGINE_V2:
        return current.parse_capture_payload(raw, options, waf_vendor=waf_vendor)
    return legacy.parse_capture_payload(raw, engine, options, waf_vendor=waf_vendor)
