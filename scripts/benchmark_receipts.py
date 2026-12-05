"""Reconcile frozen benchmark measurements against every final attempt receipt."""

import json
from dataclasses import asdict

from harness.ledger import Receipt
from harness.plan import Attempt, Budget, preflight
from scripts.audit import digest
from scripts.benchmark import Benchmark
from scripts.benchmark_report import _phase_evidence


def reconcile(benchmark: Benchmark, phase: str, attempts: tuple[Attempt, ...], *,
              budget: Budget, receipts, measurements) -> dict:
    """Verify complete attempt accounting for one cohort.

    The supervisor supplies the approved attempt plan and authentic ledger
    export. Reconciliation checks their consistency, while the independent
    reviewer still verifies source provenance and evaluator outcomes.
    """
    plans = benchmark.plans()
    if phase not in plans:
        raise ValueError("unknown benchmark phase")
    plan = plans[phase]
    measured = _phase_evidence(plan, measurements)
    reserved = preflight(attempts, budget=budget)
    planned = {(attempt.run_id, attempt.number): attempt for attempt in attempts}
    expected_runs = {row.run_id for row in measured}
    if {attempt.run_id for attempt in attempts} != expected_runs:
        raise ValueError("attempt plan must cover exactly the frozen phase")

    actual = {}
    totals = dict.fromkeys(expected_runs, 0)
    for receipt in receipts:
        if type(receipt) is not Receipt or type(receipt.cost_micros) is not int or receipt.cost_micros < 0:
            raise ValueError("invalid final attempt receipt")
        key = (receipt.attempt.run_id, receipt.attempt.number)
        if planned.get(key) != receipt.attempt or key in actual:
            raise ValueError("unexpected or duplicate attempt receipt")
        if receipt.over_ceiling:
            raise ValueError("actual attempt cost exceeded its reserved ceiling")
        actual[key] = receipt
        totals[receipt.attempt.run_id] += receipt.cost_micros

    if actual.keys() != planned.keys():
        raise ValueError("final attempt receipts are incomplete")
    if any(totals[row.run_id] != row.model_cost_micros + row.tool_cost_micros for row in measured):
        raise ValueError("measured run cost differs from its final attempt receipts")

    evidence = json.dumps({
        "version": 1,
        "benchmark": benchmark.sha256,
        "phase": phase,
        "budget": asdict(budget),
        "attempt_plan": [asdict(attempt) for attempt in attempts],
        "receipts": [asdict(actual[key]) for key in sorted(actual)],
        "measurements": [asdict(row) for row in measured],
    }, sort_keys=True, separators=(",", ":"))
    return {
        "version": 1,
        "benchmark_sha256": benchmark.sha256,
        "phase": phase,
        "reconciliation_sha256": digest(evidence),
        "runs": len(totals),
        "attempts": len(actual),
        "reserved_micros": reserved,
        "actual_cost_micros": sum(totals.values()),
    }
