"""Persistent budget reservations and recovery, without provider dispatch."""

from concurrent.futures import ThreadPoolExecutor

import pytest

from harness.ledger import Assessment, AttemptLedger, Evaluation, Receipt
from harness.plan import Attempt, Budget


def test_reopens_after_interruption_and_accounts_for_all_attempts(tmp_path):
    path = tmp_path / "experiment.db"
    attempts = Attempt("run", 1, 2), Attempt("run", 2, 3)
    budget = Budget(2, 5)
    ledger = AttemptLedger(path, attempts, budget=budget)
    assert ledger.pending_attempt() is None
    assert ledger.reserve_next() == attempts[0]

    reopened = AttemptLedger(path, attempts, budget=budget)
    assert reopened.pending_attempt() == attempts[0]
    assert reopened.receipts() == ()
    with pytest.raises(ValueError, match="reconcile"):
        reopened.reserve_next()
    with pytest.raises(ValueError, match="does not match"):
        reopened.record_cost(attempts[1], cost_micros=0)
    assert reopened.pending_attempt() == attempts[0]
    reopened.record_cost(attempts[0], cost_micros=2)
    with pytest.raises(ValueError, match="does not match"):
        ledger.record_cost(attempts[0], cost_micros=2)
    assert reopened.reserve_next() == attempts[1]
    reopened.record_cost(attempts[1], cost_micros=1)
    assert ledger.receipts() == (Receipt(attempts[0], 2), Receipt(attempts[1], 1))
    assert ledger.reserve_next() is None


def test_ceiling_breach_is_recorded_and_blocks_further_reservations(tmp_path):
    path = tmp_path / "experiment.db"
    attempts = Attempt("a", 1, 2), Attempt("b", 1, 3)
    budget = Budget(2, 5)
    ledger = AttemptLedger(path, attempts, budget=budget)
    assert ledger.reserve_next() == attempts[0]
    assert ledger.record_cost(attempts[0], cost_micros=3).over_ceiling
    reopened = AttemptLedger(path, attempts, budget=budget)
    assert reopened.pending_attempt() is None
    assert reopened.receipts() == (Receipt(attempts[0], 3),)
    with pytest.raises(ValueError, match="exceeded its reserved ceiling"):
        reopened.reserve_next()


def test_explicit_budget_and_plan_bind_the_database(tmp_path):
    path = tmp_path / "experiment.db"
    attempts = (Attempt("a", 1, 5),)
    with pytest.raises(ValueError, match="exceeds budget"):
        AttemptLedger(path, attempts, budget=Budget(1, 4))
    assert not path.exists()
    AttemptLedger(path, attempts, budget=Budget(1, 5))
    with pytest.raises(ValueError, match="different plan or budget"):
        AttemptLedger(path, attempts, budget=Budget(1, 6))
    with pytest.raises(ValueError, match="different plan or budget"):
        AttemptLedger(path, (Attempt("b", 1, 5),), budget=Budget(1, 5))


@pytest.mark.parametrize("cost", [True, -1])
def test_invalid_cost_does_not_release_reservation(tmp_path, cost):
    attempt = Attempt("a", 1, 0)
    ledger = AttemptLedger(tmp_path / "experiment.db", (attempt,), budget=Budget(1, 0))
    ledger.reserve_next()
    with pytest.raises(ValueError, match="nonnegative integer"):
        ledger.record_cost(attempt, cost_micros=cost)
    assert ledger.pending_attempt() == attempt


def test_only_one_worker_can_reserve(tmp_path):
    attempt = Attempt("a", 1, 2**63)
    ledger = AttemptLedger(tmp_path / "experiment.db", (attempt,), budget=Budget(1, 2**63))
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(ledger.reserve_next) for _ in range(2)]
    successes = [future.result() for future in futures if future.exception() is None]
    failures = [future.exception() for future in futures if future.exception() is not None]
    assert successes == [attempt]
    assert len(failures) == 1 and "outstanding reservation" in str(failures[0])
    ledger.record_cost(attempt, cost_micros=2**63)
    assert ledger.receipts() == (Receipt(attempt, 2**63),)


def test_assessments_are_bound_to_cost_and_immutable(tmp_path):
    attempt = Attempt("a", 1, 2)
    ledger = AttemptLedger(tmp_path / "experiment.db", (attempt,), budget=Budget(1, 2))
    result = Assessment("evaluated", Evaluation(False, True))
    with pytest.raises(ValueError, match="matching final cost receipt"):
        ledger.record_assessment(Receipt(attempt, 2), result)
    ledger.reserve_next()
    receipt = ledger.record_cost(attempt, cost_micros=2)
    assert ledger.assessments() == ()
    with pytest.raises(ValueError, match="matching final cost receipt"):
        ledger.record_assessment(Receipt(attempt, 1), result)
    with pytest.raises(ValueError, match="reflect any cost ceiling breach"):
        ledger.record_assessment(receipt, Assessment("over_ceiling"))
    ledger.record_assessment(receipt, result)
    ledger.record_assessment(receipt, result)
    with pytest.raises(ValueError, match="already recorded"):
        ledger.record_assessment(receipt, Assessment("provider_failed"))
    assert ledger.assessments() == ((receipt, result),)


@pytest.mark.parametrize("status, evaluation", [
    ("evaluated", None), ("provider_failed", Evaluation(True, False)), ("unknown", None),
])
def test_invalid_assessment_records(status, evaluation):
    with pytest.raises(ValueError):
        Assessment(status, evaluation)
