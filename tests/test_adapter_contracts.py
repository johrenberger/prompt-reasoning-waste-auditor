"""Offline reference fixtures for adapter model and token contracts."""

import pytest

from adapters.contracts import ModelPin, Tokens, normalize_tokens


def usage(**changes):
    values = dict(input_count=100, cached_input=25, input_includes_cache=True,
                  output_count=10, reasoning_output=4, output_includes_reasoning=True)
    return normalize_tokens(**(values | changes))


def test_normalizes_host_conventions_without_double_counting():
    inclusive = usage()
    exclusive = usage(input_count=75, input_includes_cache=False,
                      output_count=6, output_includes_reasoning=False)
    assert inclusive == exclusive == Tokens(100, 25, 10, 4)
    assert exclusive.total == 110


def test_missing_telemetry_remains_distinct_from_zero():
    assert usage(cached_input=None, reasoning_output=None) == Tokens(100, None, 10, None)
    assert usage(cached_input=0, input_includes_cache=False).input_total == 100
    assert usage(cached_input=None, input_includes_cache=False).total is None
    assert usage(reasoning_output=None, output_includes_reasoning=False).total is None
    assert usage(input_count=None).input_total is None


@pytest.mark.parametrize("changes, message", [
    ({"input_count": True}, "token counts"),
    ({"output_count": -1}, "token counts"),
    ({"cached_input": 2.5}, "token counts"),
    ({"input_includes_cache": 1}, "counting convention"),
    ({"reasoning_output": 11}, "detail exceeds"),
])
def test_rejects_invalid_or_inconsistent_telemetry(changes, message):
    with pytest.raises(ValueError, match=message):
        usage(**changes)


def test_pin_rejects_model_and_config_drift():
    class UnverifiedIdentity:
        def __eq__(self, other):
            return True

    expected = ModelPin("provider/model-2026-01", "1" * 64)
    assert expected.verify(ModelPin("provider/model-2026-01", "1" * 64)) is None
    for observed in (ModelPin("provider/model-2026-02", "1" * 64),
                     ModelPin("provider/model-2026-01", "2" * 64), None, UnverifiedIdentity()):
        with pytest.raises(ValueError, match="differs from the frozen pin"):
            expected.verify(observed)


@pytest.mark.parametrize("model, digest", [
    (None, "1" * 64), ("", "1" * 64), (" model", "1" * 64),
    ("model", None), ("model", "X" * 64), ("model", "1" * 63),
])
def test_pin_requires_exact_identity_and_valid_digest(model, digest):
    with pytest.raises(ValueError):
        ModelPin(model, digest)
