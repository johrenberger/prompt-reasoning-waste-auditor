"""Provider-neutral model identity and token telemetry for host adapters."""

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class ModelPin:
    """Exact model identity and digest of the effective non-secret config."""

    model_id: str
    config_sha256: str

    def __post_init__(self):
        if type(self.model_id) is not str or not self.model_id or self.model_id.strip() != self.model_id:
            raise ValueError("exact model ID required")
        if type(self.config_sha256) is not str or not re.fullmatch("[0-9a-f]{64}", self.config_sha256):
            raise ValueError("configuration digest must be lowercase SHA-256 hex")

    def verify(self, observed: "ModelPin") -> None:
        """Reject an adapter result whose effective model or config drifted."""
        if type(observed) is not ModelPin or self != observed:
            raise ValueError("effective model or configuration differs from the frozen pin")


@dataclass(frozen=True)
class Tokens:
    """Normalized totals include cached input and reasoning output once."""

    input_total: int | None
    cached_input: int | None
    output_total: int | None
    reasoning_output: int | None
    cache_write_input: int | None = None

    @property
    def total(self) -> int | None:
        if self.input_total is None or self.output_total is None:
            return None
        return self.input_total + self.output_total


def _normalize(total, detail, includes_detail):
    if type(includes_detail) is not bool:
        raise ValueError("a boolean token counting convention is required")
    for value in (total, detail):
        if value is not None and (type(value) is not int or value < 0):
            raise ValueError("token counts must be nonnegative integers or unavailable")
    if total is None:
        return None
    if includes_detail:
        if detail is not None and detail > total:
            raise ValueError("token detail exceeds its inclusive total")
        return total
    if detail is None:
        return None
    return total + detail


def normalize_tokens(
    *,
    input_count: int | None,
    cached_input: int | None,
    input_includes_cache: bool,
    output_count: int | None,
    reasoning_output: int | None,
    output_includes_reasoning: bool,
    cache_write_input: int | None = None,
    add_cache_write_to_input: bool = False,
) -> Tokens:
    """Normalize a host's documented counting convention.

    Pass None for unavailable fields and zero for known absence. Totals from
    exclusive counters stay unavailable when their separate component is absent.
    """
    if cache_write_input is not None and (type(cache_write_input) is not int or cache_write_input < 0):
        raise ValueError("cache write count must be a nonnegative integer or unavailable")
    if type(add_cache_write_to_input) is not bool:
        raise ValueError("a boolean cache write convention is required")
    input_total = _normalize(input_count, cached_input, input_includes_cache)
    if add_cache_write_to_input:
        input_total = _normalize(input_total, cache_write_input, False)
    return Tokens(
        input_total=input_total,
        cached_input=cached_input,
        output_total=_normalize(output_count, reasoning_output, output_includes_reasoning),
        reasoning_output=reasoning_output,
        cache_write_input=cache_write_input,
    )
