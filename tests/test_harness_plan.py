"""Harness preflight behavior at the attempt and cost boundaries."""

import pytest

from harness.plan import Attempt, Budget, preflight


def test_interleaved_attempts_reserve_every_cost():
    attempts = (Attempt("a", 1, 20), Attempt("b", 1, 45), Attempt("a", 2, 35))
    assert preflight(attempts, budget=Budget(3, 100)) == 100
    assert preflight((Attempt("a", 1, 0),), budget=Budget(1, 0)) == 0
    with pytest.raises(ValueError, match="planned cost exceeds budget"):
        preflight(attempts, budget=Budget(3, 99))
    with pytest.raises(ValueError, match="attempt ceiling exceeded"):
        preflight(attempts, budget=Budget(2, 100))


@pytest.mark.parametrize("attempts", [(), [Attempt("a", 1, 1)]])
def test_requires_immutable_nonempty_plan(attempts):
    with pytest.raises(ValueError, match="invalid plan"):
        preflight(attempts, budget=Budget(1, 1))


def test_rejects_missing_budget_invalid_attempts_and_numbering_gaps():
    with pytest.raises(ValueError, match="explicit budget"):
        preflight((Attempt("a", 1, 0),), budget=None)
    with pytest.raises(ValueError, match="invalid planned attempt"):
        preflight(({},), budget=Budget(1, 0))
    for number in (1, 3):
        with pytest.raises(ValueError, match="consecutive per run"):
            preflight((Attempt("a", 1, 0), Attempt("a", number, 0)), budget=Budget(2, 0))


@pytest.mark.parametrize("args", [(None, 1, 0), ("", 1, 0), ("a", True, 0),
                                  ("a", 0, 0), ("a", 1, 1.5), ("a", 1, -1)])
def test_attempt_validation(args):
    with pytest.raises(ValueError):
        Attempt(*args)


@pytest.mark.parametrize("args", [(True, 0), (0, 0), (1, True), (1, -1)])
def test_budget_validation(args):
    with pytest.raises(ValueError):
        Budget(*args)
