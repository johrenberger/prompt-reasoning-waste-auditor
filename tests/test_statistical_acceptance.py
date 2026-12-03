"""Reference examples and fail-closed checks for cluster screening."""

from dataclasses import replace
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit import schedule
from statistical_acceptance import _holm, _upper_tail, screen_experiment
from statistical_evidence import Outcome


def experiment(tasks=40, variants=("V0", "V1"), *, critical=None, sparse=False):
    plan = schedule([str(i) for i in range(tasks)], ["A", "B"], list(variants), 2, 17)
    outcomes = []
    for row in plan:
        task = int(row["task"])
        baseline = row["variant"] == "V0"
        success = task < (4 if sparse else (36 if baseline else 39))
        cost = 10 + task % 5 if baseline else 5 + task % 3
        outcomes.append(Outcome(row["run_id"], success, cost, row["variant"] == critical))
    return plan, outcomes


def test_reference_t_tail_and_holm():
    # Sample SD is 2, SE is 1, and t=2 with 3 degrees of freedom.
    assert _upper_tail(2, np.array([-2, 0, 0, 2]) * np.sqrt(1.5)) == pytest.approx(
        0.06966298427942155
    )
    assert _holm({"a": .01, "b": .012, "c": .04, "d": .8}) == pytest.approx(
        {"a": .04, "b": .04, "c": .08, "d": .8}
    )


def test_paired_screen_and_determinism():
    plan, outcomes = experiment(variants=("V0", "V1", "V2"))
    result = screen_experiment(plan, outcomes)
    assert result == screen_experiment(reversed(plan), reversed(outcomes))
    report = result["V1"]
    assert report.success_delta == pytest.approx(.075)
    assert report.observed_savings == pytest.approx(1 - (239 / 39) / (480 / 36))
    assert report.model_deltas == pytest.approx({"A": .075, "B": .075})
    assert report.adjusted_p == pytest.approx(2 * max(report.success_p, report.cost_p))
    assert report.passes_screen


@pytest.mark.parametrize("critical", ["V0", "V1"])
def test_critical_violations_block(critical):
    report = screen_experiment(*experiment(critical=critical))["V1"]
    assert report.adjusted_p < .05
    assert not report.passes_screen


def test_sparse_and_degenerate_evidence():
    report = screen_experiment(*experiment(sparse=True))["V1"]
    assert report.adjusted_p == 1
    assert report.observed_savings is None
    assert not report.passes_screen
    assert _upper_tail(1, np.ones(20)) == 1
    with np.errstate(invalid="ignore"):
        assert _upper_tail(1, np.full(20, np.inf)) == 1


@pytest.mark.parametrize("zero_baseline_only", [True, False])
def test_undefined_savings(zero_baseline_only):
    plan, outcomes = experiment()
    outcomes = [
        replace(outcome, cost=0) if row["variant"] == "V0" or not zero_baseline_only else outcome
        for row, outcome in zip(plan, outcomes)
    ]
    report = screen_experiment(plan, outcomes)["V1"]
    assert report.cost_p == report.adjusted_p == 1
    assert report.observed_savings is None
    assert not report.passes_screen


def test_unbalanced_and_small_designs():
    with pytest.raises(ValueError, match="20 paired tasks"):
        screen_experiment(*experiment(tasks=19))
    plan, outcomes = experiment()
    retained = [
        (row, outcome) for row, outcome in zip(plan, outcomes)
        if (row["task"], row["model"]) != ("0", "A")
    ]
    with pytest.raises(ValueError, match="inconsistent model and repetition"):
        screen_experiment(*zip(*retained))


def test_model_regression_blocks_a_pooled_pass():
    plan, outcomes = experiment()
    limits = {("A", "V0"): 39, ("A", "V1"): 36, ("B", "V0"): 10, ("B", "V1"): 39}
    outcomes = [
        replace(outcome, verified_success=int(row["task"]) < limits[row["model"], row["variant"]])
        for row, outcome in zip(plan, outcomes)
    ]
    report = screen_experiment(plan, outcomes)["V1"]
    assert report.adjusted_p <= .05
    assert report.observed_savings >= .15
    assert report.model_deltas["A"] == pytest.approx(-.075)
    assert not report.passes_screen
