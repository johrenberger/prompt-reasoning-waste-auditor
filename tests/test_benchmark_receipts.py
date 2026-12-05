"""Benchmark accounting across all attempts, including retries."""

from dataclasses import replace

import pytest

from harness.ledger import Receipt
from harness.plan import Attempt, Budget
from scripts.benchmark_receipts import reconcile
from test_benchmark import FROZEN
from test_benchmark_report import measurements


def bundle(phase="discovery"):
    rows = measurements()[0 if phase == "discovery" else 1]
    attempts, receipts = [], []
    retried = next(row.run_id for row in rows if row.model_cost_micros == 9)
    for row in rows:
        cost = row.model_cost_micros + row.tool_cost_micros
        charges = (2, cost - 2) if row.run_id == retried else (cost,)
        for number, charge in enumerate(charges, 1):
            attempt = Attempt(row.run_id, number, charge)
            attempts.append(attempt)
            receipts.append(Receipt(attempt, charge))
    return tuple(attempts), Budget(len(attempts), 1320), receipts, rows


def audit(attempts, budget, receipts, rows, *, phase="discovery"):
    return reconcile(FROZEN, phase, attempts, budget=budget, receipts=receipts, measurements=rows)


def test_reconciliation_includes_retry_charges_and_is_order_independent():
    attempts, budget, receipts, rows = bundle()
    report = audit(attempts, budget, receipts, rows)
    assert report == audit(attempts, budget, reversed(receipts), reversed(rows))
    assert report["runs"] == 240 and report["attempts"] == 241
    assert report["reserved_micros"] == report["actual_cost_micros"] == 1320
    assert report["benchmark_sha256"] == FROZEN.sha256
    held_out = audit(*bundle("confirmation"), phase="confirmation")
    assert held_out["reconciliation_sha256"] != report["reconciliation_sha256"]


@pytest.mark.parametrize("change,message", [
    (lambda rows: rows[:-1], "receipts are incomplete"),
    (lambda rows: rows + [rows[0]], "unexpected or duplicate"),
    (lambda rows: rows + [Receipt(Attempt("unexpected", 1, 0), 0)], "unexpected or duplicate"),
    (lambda rows: rows + [replace(rows[0], cost_micros=True)], "invalid final attempt receipt"),
    (lambda rows: rows + [replace(rows[0], cost_micros=-1)], "invalid final attempt receipt"),
    (lambda rows: rows + [None], "invalid final attempt receipt"),
    (lambda rows: [replace(rows[0], cost_micros=rows[0].cost_micros + 1), *rows[1:]], "exceeded"),
    (lambda rows: [replace(rows[0], cost_micros=rows[0].cost_micros - 1), *rows[1:]], "measured run cost"),
])
def test_rejects_incomplete_or_inconsistent_attempt_ledgers(change, message):
    attempts, budget, receipts, rows = bundle()
    with pytest.raises(ValueError, match=message):
        audit(attempts, budget, change(receipts), rows)


def test_rejects_wrong_phase_attempt_plan_or_budget():
    attempts, budget, receipts, rows = bundle()
    with pytest.raises(ValueError, match="unknown benchmark phase"):
        audit(attempts, budget, receipts, rows, phase="other")
    with pytest.raises(ValueError, match="exactly the frozen phase"):
        audit((Attempt("extra", 1, 0), *attempts), replace(budget, max_attempts=242), receipts, rows)
    with pytest.raises(ValueError, match="planned cost exceeds budget"):
        audit(attempts, replace(budget, max_cost_micros=1319), receipts, rows)
    with pytest.raises(ValueError, match="benchmark measurements are incomplete"):
        audit(attempts, budget, receipts, rows[:-1])
