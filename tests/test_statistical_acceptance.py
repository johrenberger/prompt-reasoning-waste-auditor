"""Reference examples and fail-closed checks for cluster screening."""

from dataclasses import FrozenInstanceError, replace
from pathlib import Path
import sys

import numpy as np
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from audit import schedule
import statistical_acceptance as acceptance
from statistical_acceptance import _clusters, _cost_test, _holm, _upper_tail, screen_experiment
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
    with pytest.raises(ValueError, match="^at least 20 paired tasks required$"):
        screen_experiment(*experiment(tasks=19))
    plan, outcomes = experiment()
    retained = [
        (row, outcome) for row, outcome in zip(plan, outcomes)
        if (row["task"], row["model"]) != ("0", "A")
    ]
    with pytest.raises(ValueError, match="^inconsistent model and repetition design across tasks$"):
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


def test_reference_cost_contrast_and_clusters():
    from scipy.stats import t

    savings, probability = _cost_test(
        np.array([1, 0, 1, 1]),
        np.array([1, 1, 1, 0]),
        np.array([3, 5, 7, 9]),
        np.array([2, 3, 4, 5]),
    )
    # Arm ratios are 8 and 14/3. The paired influence vector is
    # (-28, 80, -4, -48)/9, whose sample standard error is sqrt(9504/972).
    assert savings == pytest.approx(5 / 12)
    assert probability == pytest.approx(t.sf((10 / 3) / np.sqrt(9504 / 972), 3))
    plan, outcomes = experiment()
    arm = acceptance.paired_evidence(plan, outcomes)["V0"]
    rates, costs = _clusters(arm, [[key for key in arm if key[0] == "0"]])
    assert rates.tolist() == [1]
    assert costs.tolist() == [10]


def test_clamps_holm_and_reports_conservative_sparse_p_values():
    assert _holm({"a": .8, "b": .9}) == {"a": 1, "b": 1}
    report = screen_experiment(*experiment(sparse=True))["V1"]
    assert report.success_p == report.cost_p == 1
    with pytest.raises(FrozenInstanceError):
        report.adjusted_p = 0


def test_exact_screening_boundaries(monkeypatch):
    monkeypatch.setattr(acceptance, "_cost_test", lambda *_: (.15, .05))
    monkeypatch.setattr(acceptance, "_upper_tail", lambda effect, _: .04 if effect == pytest.approx(.10) else 1)
    plan, outcomes = experiment(tasks=20)
    limits = {("A", "V0"): 16, ("A", "V1"): 15, ("B", "V0"): 14, ("B", "V1"): 17}
    outcomes = [
        replace(outcome, verified_success=int(row["task"]) < limits[row["model"], row["variant"]])
        for row, outcome in zip(plan, outcomes)
    ]
    assert screen_experiment(plan, outcomes)["V1"].passes_screen
    monkeypatch.setattr(acceptance, "_cost_test", lambda *_: (.15, .051))
    assert not screen_experiment(plan, outcomes)["V1"].passes_screen


def test_five_successful_tasks_enable_inference():
    plan, outcomes = experiment(tasks=20)
    outcomes = [
        replace(outcome, verified_success=int(row["task"]) < (5 if row["variant"] == "V0" else 6))
        for row, outcome in zip(plan, outcomes)
    ]
    assert screen_experiment(plan, outcomes)["V1"].observed_savings is not None
