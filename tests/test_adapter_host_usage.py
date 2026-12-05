"""Offline fixtures for Claude Code and OpenClaw's recorded JSON formats."""

import json

import pytest

from adapters import claude_code, openclaw
from adapters._json import read_object
from adapters.contracts import ModelPin, Tokens, normalize_tokens


CLAUDE = ModelPin("claude-pinned", "a" * 64)
OPENCLAW = ModelPin("provider/model-pinned", "b" * 64)
CLAUDE_RESULT = {
    "type": "result", "subtype": "success", "is_error": False,
    "modelUsage": {"claude-pinned": {
        "inputTokens": 70, "cacheReadInputTokens": 20, "cacheCreationInputTokens": 10,
        "outputTokens": 12, "thinkingTokens": 3,
    }},
    "usage": {"input_tokens": 1},
    "result": "fixture-transcript",
}
OPENCLAW_RESULT = {
    "ok": True, "status": "ok", "provider": "provider", "model": "model-pinned",
    "usage": {"input": 70, "cacheRead": 20, "cacheWrite": 10, "output": 12, "reasoningTokens": 3},
    "final": "fixture-transcript",
}


@pytest.mark.parametrize("adapter,pin,result", [
    (claude_code, CLAUDE, CLAUDE_RESULT), (openclaw, OPENCLAW, OPENCLAW_RESULT),
])
def test_normalizes_separate_input_buckets_without_retaining_output(adapter, pin, result):
    tokens = adapter.read_usage(json.dumps(result), expected=pin, observed=pin)
    assert tokens == Tokens(100, 20, 12, 3, 10)
    assert tokens.total == 112
    assert "fixture-transcript" not in repr(tokens)
    with pytest.raises(ValueError, match="differs from the frozen pin"):
        adapter.read_usage("invalid", expected=pin, observed=ModelPin(pin.model_id, "f" * 64))


@pytest.mark.parametrize("model_usage,expected", [
    (None, Tokens(None, None, None, None)),
    ({}, Tokens(None, None, None, None)),
    ({"claude-pinned": {"inputTokens": 4, "outputTokens": 7, "cacheReadInputTokens": 0}},
     Tokens(None, 0, 7, None)),
    ({"claude-pinned": {"inputTokens": 4, "outputTokens": 7, "cacheReadInputTokens": 0,
                       "cacheCreationInputTokens": 0}}, Tokens(4, 0, 7, None, 0)),
])
def test_claude_missing_and_zero_are_distinct(model_usage, expected):
    result = dict(CLAUDE_RESULT, modelUsage=model_usage)
    assert claude_code.read_usage(json.dumps(result), expected=CLAUDE, observed=CLAUDE) == expected


@pytest.mark.parametrize("changes,message", [
    ({"type": "event"}, "successful result"),
    ({"subtype": "error_during_execution"}, "successful result"),
    ({"is_error": 0}, "successful result"),
    ({"modelUsage": []}, "invalid Claude Code model usage"),
    ({"modelUsage": {"claude-pinned": []}}, "invalid Claude Code model usage"),
    ({"modelUsage": {"claude-pinned": {}, "fallback": {}}}, "single frozen model"),
])
def test_claude_rejects_invalid_results(changes, message):
    with pytest.raises(ValueError, match=message) as caught:
        claude_code.read_usage(json.dumps(CLAUDE_RESULT | changes), expected=CLAUDE, observed=CLAUDE)
    assert "fixture-transcript" not in str(caught.value)


def test_openclaw_missing_optional_usage():
    for usage, tokens in [
        (None, Tokens(None, None, None, None)),
        ({"input": 3, "output": 1, "cacheRead": 0}, Tokens(None, 0, 1, None)),
    ]:
        result = dict(OPENCLAW_RESULT, usage=usage)
        assert openclaw.read_usage(json.dumps(result), expected=OPENCLAW, observed=OPENCLAW) == tokens


@pytest.mark.parametrize("changes,message", [
    ({"status": "error"}, "successful result"),
    ({"ok": False}, "successful result"),
    ({"provider": None}, "provider and model"),
    ({"provider": ""}, "provider and model"),
    ({"provider": "name/other"}, "provider and model"),
    ({"model": None}, "provider and model"),
    ({"model": ""}, "provider and model"),
    ({"model": "fallback"}, "frozen model"),
    ({"usage": []}, "invalid OpenClaw usage"),
])
def test_openclaw_rejects_invalid_results(changes, message):
    with pytest.raises(ValueError, match=message) as caught:
        openclaw.read_usage(json.dumps(OPENCLAW_RESULT | changes), expected=OPENCLAW, observed=OPENCLAW)
    assert "fixture-transcript" not in str(caught.value)


@pytest.mark.parametrize("document,message", [
    (None, "bounded JSON text"),
    (" " * 8_388_609, "bounded JSON text"),
    ("{", "invalid host telemetry JSON"),
    ("[]", "JSON object"),
])
def test_invalid_host_json(document, message):
    with pytest.raises(ValueError, match=message):
        read_object(document)


def test_cache_write_convention_requires_explicit_boolean():
    with pytest.raises(ValueError, match="boolean cache write convention"):
        normalize_tokens(
            input_count=0, cached_input=0, input_includes_cache=True, output_count=0,
            reasoning_output=0, output_includes_reasoning=True, add_cache_write_to_input=1,
        )
