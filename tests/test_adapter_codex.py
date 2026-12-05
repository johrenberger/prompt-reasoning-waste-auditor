"""Offline Codex CLI JSONL telemetry fixtures."""

import json

import pytest

from adapters.codex import read_usage
from adapters.contracts import ModelPin, Tokens


PIN = ModelPin("model-snapshot", "a" * 64)
THREAD = '{"type":"thread.started","thread_id":"fixture"}'
TURN = '{"type":"turn.started"}'


def done(**usage):
    return json.dumps({"type": "turn.completed", "usage": usage})


def read(*lines, observed=PIN):
    return read_usage(iter(lines), expected=PIN, observed=observed)


def test_inclusive_counters_and_output_redaction():
    usage = read(
        THREAD, TURN, '{"type":"item.completed","item":{"text":"fixture-secret"}}',
        done(input_tokens=100, cached_input_tokens=23, cache_write_input_tokens=4,
             output_tokens=16, reasoning_output_tokens=11),
    )
    assert usage == Tokens(100, 23, 16, 11, 4)
    assert usage.total == 116
    assert "fixture-secret" not in repr(usage)


def test_legacy_fields_and_ambiguous_zero_report():
    assert read(THREAD, TURN, done(input_tokens=10, cached_input_tokens=0, output_tokens=2)) == (
        Tokens(10, 0, 2, None)
    )
    assert read(THREAD, TURN, done(input_tokens=0, cached_input_tokens=0, output_tokens=0,
                                    reasoning_output_tokens=0, cache_write_input_tokens=0)) == (
        Tokens(None, None, None, None)
    )
    assert read(THREAD, TURN, done(input_tokens=0, output_tokens=0, cache_write_input_tokens=2)) == (
        Tokens(0, None, 0, None, 2)
    )


@pytest.mark.parametrize("lines,message", [
    (("{",), "invalid Codex JSONL"),
    (("[]",), "invalid Codex JSONL"),
    (('{"type": 2}',), "invalid Codex JSONL"),
    ((THREAD, THREAD), "unexpected Codex thread"),
    ((TURN,), "unexpected Codex turn start"),
    ((THREAD, TURN, TURN), "unexpected Codex turn start"),
    ((THREAD, TURN, done(), done()), "unexpected Codex turn completion"),
    ((THREAD, TURN, '{"type":"turn.completed","usage":[]}'), "missing usage"),
    ((THREAD, TURN), "no completed turn"),
    ((THREAD, TURN, '{"type":"turn.failed","detail":"fixture-secret"}'), "reported a failure"),
    ((THREAD, TURN, '{"type":"error","message":"fixture-secret"}'), "reported a failure"),
])
def test_rejects_bad_transcript_without_echoing_content(lines, message):
    with pytest.raises(ValueError, match=message) as caught:
        read(*lines)
    assert "fixture-secret" not in str(caught.value)


def test_pin_is_verified_before_reading_and_events_are_bounded(monkeypatch):
    def unreadable():
        pytest.fail("unexpected telemetry access")
        yield

    with pytest.raises(ValueError, match="differs from the frozen pin"):
        read_usage(unreadable(), expected=PIN, observed=ModelPin("other-model", "a" * 64))
    monkeypatch.setattr("adapters.codex._MAX_EVENT_LENGTH", 5)
    with pytest.raises(ValueError, match="size limit"):
        read(THREAD)


@pytest.mark.parametrize("cache_writes", [True, -1])
def test_invalid_cache_write_count(cache_writes):
    with pytest.raises(ValueError, match="cache write count"):
        read(THREAD, TURN, done(input_tokens=15, output_tokens=2, cache_write_input_tokens=cache_writes))
