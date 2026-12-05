"""Read token accounting from the OpenClaw agent exec JSON envelope."""

from adapters._json import read_object
from adapters.contracts import ModelPin, Tokens, normalize_tokens


def read_usage(document: str, *, expected: ModelPin, observed: ModelPin) -> Tokens:
    """Require a successful result with the pinned provider-qualified model.

    The supervisor must pin the effective config and disable provider/model
    fallbacks. The envelope's model identifies the result, and by itself
    cannot attest the identity of every billed request.
    """
    expected.verify(observed)
    result = read_object(document)
    if result.get("status") != "ok" or result.get("ok") is not True:
        raise ValueError("OpenClaw did not report a successful result")
    provider, model = result.get("provider"), result.get("model")
    if type(provider) is not str or not provider or "/" in provider or type(model) is not str or not model:
        raise ValueError("OpenClaw did not report a provider and model")
    if f"{provider}/{model}" != expected.model_id:
        raise ValueError("OpenClaw result differs from the frozen model")
    usage = result.get("usage")
    if usage is None:
        return Tokens(None, None, None, None)
    if not isinstance(usage, dict):
        raise ValueError("invalid OpenClaw usage")
    return normalize_tokens(
        input_count=usage.get("input"),
        cached_input=usage.get("cacheRead"),
        input_includes_cache=False,
        output_count=usage.get("output"),
        reasoning_output=usage.get("reasoningTokens"),
        output_includes_reasoning=True,
        cache_write_input=usage.get("cacheWrite"),
        add_cache_write_to_input=True,
    )
