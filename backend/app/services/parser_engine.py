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

CAPTURE_ENGINE_V2 = current.CAPTURE_ENGINE_V2
PROTOCOL_ENGINE = protocol_reader.HTTP_PARSER_VERSION
SERIALIZED_HTTP_ENGINE = serialized_reader.HTTP_PARSER_VERSION


def validate_options(engine, options):
    if engine in {PROTOCOL_ENGINE, SERIALIZED_HTTP_ENGINE}:
        return legacy.validate_options(LEGACY_ENGINE, options)
    return current.validate_options(options) if engine == CAPTURE_ENGINE_V2 else legacy.validate_options(engine, options)


def parse_capture_payload(raw, engine, options, *, waf_vendor=None):
    if engine == PROTOCOL_ENGINE:
        validate_options(engine, options)
        return protocol_reader.parse_http_payload(raw)
    if engine == SERIALIZED_HTTP_ENGINE:
        validate_options(engine, options)
        return serialized_reader.parse_http_payload(raw)
    if engine == CAPTURE_ENGINE_V2:
        return current.parse_capture_payload(raw, options, waf_vendor=waf_vendor)
    return legacy.parse_capture_payload(raw, engine, options, waf_vendor=waf_vendor)
