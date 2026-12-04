"""Reference fixtures for paired evidence and observed metrics."""

from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit import schedule
from statistical_evidence import Outcome, observed_metrics, paired_evidence


@pytest.fixture
def evidence():
    plan = schedule(["T"], ["M"], ["V0", "V1"], 2, 42)
    outcomes = [
        Outcome(row["run_id"], row["variant"] == "V0" and row["repetition"] == 1,
                2 if row["variant"] == "V0" else 1, row["variant"] == "V1")
        for row in plan
    ]
    return plan, outcomes


def test_paired_reference_metrics(evidence):
    plan, outcomes = evidence
    paired = paired_evidence(plan, reversed(outcomes))
    assert paired["V0"].keys() == paired["V1"].keys() == {("T", "M", 1), ("T", "M", 2)}
    baseline = observed_metrics(paired["V0"].values())
    treatment = observed_metrics(paired["V1"].values())
    assert baseline.success_rate == 0.5
    assert baseline.cost_per_success == 4
    assert baseline.critical_violations == 0
    assert treatment.success_rate == 0
    assert treatment.cost_per_success is None
    assert treatment.total_cost == 2
    assert treatment.critical_violations == 2


@pytest.mark.parametrize("change, message", [
    (lambda plan: plan + [plan[0]], "duplicate planned run ID"),
    (lambda plan: plan + [dict(plan[0], run_id="extra")], "duplicate planned variant within block"),
    (lambda plan: [], "baseline and treatment required"),
    (lambda plan: plan[:-1], "unpaired plan"),
])
def test_rejects_invalid_plan(evidence, change, message):
    plan, outcomes = evidence
    with pytest.raises(ValueError, match=f"^{message}$"):
        paired_evidence(change(plan), outcomes)


@pytest.mark.parametrize("change, message", [
    (lambda rows: rows[:-1], "missing outcomes"),
    (lambda rows: rows + [rows[0]], "unknown or duplicate outcome run ID"),
    (lambda rows: rows + [replace(rows[0], run_id="extra")], "unknown or duplicate outcome run ID"),
    (lambda rows: [replace(rows[0], verified_success=1)], "outcome flags must be boolean"),
    (lambda rows: [replace(rows[0], critical_violation=None)], "outcome flags must be boolean"),
    (lambda rows: [replace(rows[0], cost=True)], "invalid outcome cost"),
    (lambda rows: [replace(rows[0], cost=float("nan"))], "invalid outcome cost"),
    (lambda rows: [replace(rows[0], cost=float("inf"))], "invalid outcome cost"),
    (lambda rows: [replace(rows[0], cost=-1)], "invalid outcome cost"),
])
def test_rejects_invalid_outcomes(evidence, change, message):
    plan, outcomes = evidence
    with pytest.raises(ValueError, match=f"^{message}$"):
        paired_evidence(plan, change(outcomes))


def test_rejects_empty_and_overflowing_totals():
    with pytest.raises(ValueError, match="^empty evidence$"):
        observed_metrics([])
    with pytest.raises(ValueError, match="^total cost exceeds numeric range$"):
        observed_metrics([Outcome("a", True, 1e308, False), Outcome("b", False, 1e308, False)])


def test_frozen_outcome_and_metrics():
    outcome = Outcome("a", True, 2, False)
    metrics = observed_metrics([outcome, Outcome("b", True, 4, False)])
    assert metrics.cost_per_success == 3
    with pytest.raises(FrozenInstanceError):
        outcome.cost = 8
    with pytest.raises(FrozenInstanceError):
        metrics.total_cost = 8


def test_cost_boundaries_and_required_treatment(evidence):
    plan, outcomes = evidence
    outcomes[0] = replace(outcomes[0], cost=0)
    outcomes[1] = replace(outcomes[1], cost=sys.float_info.max)
    paired = paired_evidence(plan, outcomes)
    assert {row.cost for rows in paired.values() for row in rows.values()} >= {
        0, sys.float_info.max,
    }
    with pytest.raises(ValueError, match="^baseline and treatment required$"):
        paired_evidence([row for row in plan if row["variant"] == "V0"], [])
