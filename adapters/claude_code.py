"""Read whole-run token accounting from a fresh Claude Code JSON result."""

from adapters._json import read_object
from adapters.contracts import ModelPin, Tokens, normalize_tokens


def read_usage(document: str, *, expected: ModelPin, observed: ModelPin) -> Tokens:
    """Use modelUsage, which includes subagents, and require the single pinned model.

    The supervisor attests effective configuration and a fresh single-shot
    invocation. Resumed sessions can include previous runs' usage.
    """
    expected.verify(observed)
    result = read_object(document)
    if result.get("type") != "result" or result.get("subtype") != "success" or result.get("is_error") is not False:
        raise ValueError("Claude Code did not report a successful result")
    model_usage = result.get("modelUsage")
    if model_usage is None or model_usage == {}:
        return Tokens(None, None, None, None)
    if not isinstance(model_usage, dict):
        raise ValueError("invalid Claude Code model usage")
    if model_usage.keys() != {expected.model_id}:
        raise ValueError("Claude Code usage differs from the single frozen model")
    usage = model_usage[expected.model_id]
    if not isinstance(usage, dict):
        raise ValueError("invalid Claude Code model usage")
    return normalize_tokens(
        input_count=usage.get("inputTokens"),
        cached_input=usage.get("cacheReadInputTokens"),
        input_includes_cache=False,
        output_count=usage.get("outputTokens"),
        reasoning_output=usage.get("thinkingTokens"),
        output_includes_reasoning=True,
        cache_write_input=usage.get("cacheCreationInputTokens"),
        add_cache_write_to_input=True,
    )
