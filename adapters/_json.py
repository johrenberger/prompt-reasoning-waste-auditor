"""Bounded decoding for single-document host telemetry exports."""

import json


def read_object(document: str) -> dict:
    if type(document) is not str or len(document) > 8_388_608:
        raise ValueError("host telemetry must be bounded JSON text")
    try:
        value = json.loads(document)
    except (ValueError, RecursionError):
        raise ValueError("invalid host telemetry JSON") from None
    if not isinstance(value, dict):
        raise ValueError("host telemetry must be a JSON object")
    return value
