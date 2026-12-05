"""Read usage from a recorded, fresh single-turn Codex exec JSONL stream."""

import json
from collections.abc import Iterable

from adapters.contracts import ModelPin, Tokens, normalize_tokens

_MAX_EVENT_LENGTH = 8_388_608


def read_usage(
    lines: Iterable[str], *, expected: ModelPin, observed: ModelPin,
) -> Tokens:
    """Return usage after checking the supervisor's effective model and config.

    The supervisor must attest that this invocation started a fresh thread.
    Codex emits cumulative thread usage, and JSONL does not attest the model,
    effective configuration, or whether an invocation resumed a thread.
    """
    expected.verify(observed)
    state = "new"
    usage = None
    for line in lines:
        if len(line) > _MAX_EVENT_LENGTH:
            raise ValueError("Codex event exceeds size limit")
        try:
            event = json.loads(line)
        except (ValueError, RecursionError):
            raise ValueError("invalid Codex JSONL event") from None
        if not isinstance(event, dict) or not isinstance(event.get("type"), str):
            raise ValueError("invalid Codex JSONL event")
        kind = event["type"]
        if kind in ("turn.failed", "error"):
            raise ValueError("Codex stream reported a failure")
        if kind == "thread.started":
            if state != "new":
                raise ValueError("unexpected Codex thread start")
            state = "thread"
        elif kind == "turn.started":
            if state != "thread":
                raise ValueError("unexpected Codex turn start")
            state = "turn"
        elif kind == "turn.completed":
            if state != "turn" or not isinstance(event.get("usage"), dict):
                raise ValueError("unexpected Codex turn completion or missing usage")
            usage = event["usage"]
            state = "complete"
    if state != "complete":
        raise ValueError("Codex stream has no completed turn")

    tokens = normalize_tokens(
        input_count=usage.get("input_tokens"),
        cached_input=usage.get("cached_input_tokens"),
        input_includes_cache=True,
        output_count=usage.get("output_tokens"),
        reasoning_output=usage.get("reasoning_output_tokens"),
        output_includes_reasoning=True,
        cache_write_input=usage.get("cache_write_input_tokens"),
    )
    # The CLI emits an all-zero Usage when it never saw a usage update.
    if tokens.total == 0 and not tokens.cache_write_input:
        return Tokens(None, None, None, None)
    return tokens
