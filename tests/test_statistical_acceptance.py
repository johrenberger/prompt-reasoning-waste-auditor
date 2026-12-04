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


def confirmation_fixture(tasks=60):
    plan = schedule([f"{i:02d}" for i in range(tasks)], ["A"], ["V0", "V1"], 1, 12)
    discovery = schedule(["discovery"], ["A"], ["V0", "V1"], 1, 12)
    outcomes = []
    for row in plan:
        task = int(row["task"])
        is_baseline = row["variant"] == "V0"
        outcomes.append(Outcome(
            row["run_id"], task % (2 if is_baseline else 19) != 0,
            10 if is_baseline else 1, False,
        ))
    return discovery, plan, outcomes


def test_finite_sample_confirmation():
    discovery, plan, outcomes = confirmation_fixture()
    report = acceptance.confirm_experiment(discovery, plan, outcomes, cost_cap=10, pairing_seed=431)["V1"]
    assert report.passes_screen
    assert report.observed_savings == pytest.approx(1 - (60 / 56) / (600 / 30))
    expected_e = np.mean([
        (1 + stake)**28 * (1 - stake * .95 / 1.05)**2
        * (1 + stake * .05 / 1.05)**30
        for stake in (.25, .50, .75, .95)
    ])
    assert report.success_p == pytest.approx(1 / expected_e)
    assert report.adjusted_p == max(report.success_p, report.cost_p)
    assert report == acceptance.confirm_experiment(
        discovery, reversed(plan), reversed(outcomes), cost_cap=10, pairing_seed=431
    )["V1"]
    # The same outcomes yield weaker inference under a looser frozen cost cap.
    loose = acceptance.confirm_experiment(discovery, plan, outcomes, cost_cap=100, pairing_seed=431)["V1"]
    assert loose.cost_p > .05
    assert not loose.passes_screen


@pytest.mark.parametrize("cap", [False, 0, -1, float("inf"), float("nan")])
def test_invalid_confirmation_cap(cap):
    with pytest.raises(ValueError, match="^invalid frozen run cost cap$"):
        acceptance.confirm_experiment(*confirmation_fixture(), cost_cap=cap, pairing_seed=431)


def test_confirmation_rejects_bad_design_and_overrun():
    discovery, plan, outcomes = confirmation_fixture()
    with pytest.raises(ValueError, match="^outcome exceeds frozen run cost cap$"):
        acceptance.confirm_experiment(discovery, plan, outcomes, cost_cap=9, pairing_seed=431)
    with pytest.raises(ValueError, match="^discovery tasks required$"):
        acceptance.confirm_experiment([], plan, outcomes, cost_cap=10, pairing_seed=431)
    with pytest.raises(ValueError, match="^confirmation tasks overlap discovery$"):
        acceptance.confirm_experiment(plan[:1], plan, outcomes, cost_cap=10, pairing_seed=431)
    expanded_discovery = discovery + [dict(row, model="B") for row in discovery]
    with pytest.raises(ValueError, match="^confirmation changed the candidate, model or repetition design$"):
        acceptance.confirm_experiment(expanded_discovery, plan, outcomes, cost_cap=10, pairing_seed=431)
    with pytest.raises(ValueError, match="^confirmation requires an even task count$"):
        acceptance.confirm_experiment(*confirmation_fixture(tasks=57), cost_cap=10, pairing_seed=431)


def test_confirmation_accepts_positive_fractional_and_maximum_caps():
    discovery, plan, outcomes = confirmation_fixture(tasks=58)
    scaled = [replace(outcome, cost=outcome.cost / 20) for outcome in outcomes]
    assert acceptance.confirm_experiment(
        discovery, plan, scaled, cost_cap=.5, pairing_seed=431
    )["V1"].passes_screen
    result = acceptance.confirm_experiment(
        discovery, plan, outcomes, cost_cap=sys.float_info.max, pairing_seed=431
    )["V1"]
    assert result.cost_p == 1


def test_bounded_mean_reference_and_null_calibration():
    from scipy.stats import binom

    # Independent Bernoulli pairs can yield -1 or +1. At the success
    # noninferiority boundary their probabilities are .525 and .475.
    # Sum the exact null probability of every rejection at n=20.
    rejected = [
        successes for successes in range(21)
        if acceptance._bounded_mean_p(
            (np.array([1.0] * successes + [-1.0] * (20 - successes)) + .05) / 1.05
        ) <= .05
    ]
    assert 0 < binom.pmf(rejected, 20, .475).sum() <= .05
    assert acceptance._bounded_mean_p(np.ones(20)) == 1
    assert acceptance._bounded_mean_p(np.array([-.9, -.8])) == 1
    values = np.array([.2, .8, .3, .9])
    expected = 1 / np.mean([
        np.prod(1 + stake * values) for stake in (.25, .50, .75, .95)
    ])
    assert acceptance._bounded_mean_p(values) == pytest.approx(expected)

@pytest.mark.parametrize("seed", [True, -1, 2**128])
def test_confirmation_requires_valid_seed(seed):
    with pytest.raises(ValueError, match="^invalid frozen pairing seed$"):
        acceptance.confirm_experiment(*confirmation_fixture(), cost_cap=10, pairing_seed=seed)


def test_reference_cross_task_cost_products(monkeypatch):
    def capture(values):
        # Symmetric cross-products over (0,1) and (2,3), scaled by 2*cap.
        assert values.tolist() == pytest.approx([.15, .25])
        return .123

    monkeypatch.setattr(acceptance, "_bounded_mean_p", capture)
    assert acceptance._bounded_cost_p(
        np.array([1, 0, 1, 1]), np.array([1, 1, 0, 1]),
        np.array([4, 3, 7, 5]), np.array([2, 4, 1, 1]), 10,
    ) == .123

def test_confirmation_keeps_selected_design_and_seed_boundaries():
    discovery, plan, outcomes = confirmation_fixture()
    discovery += [dict(row, variant="V2") for row in discovery if row["variant"] == "V1"]
    first = acceptance.confirm_experiment(discovery, plan, outcomes, cost_cap=10, pairing_seed=0)
    second = acceptance.confirm_experiment(discovery, plan, outcomes, cost_cap=10, pairing_seed=2**128-1)
    assert first["V1"].passes_screen and second["V1"].passes_screen
    assert first["V1"].success_p == pytest.approx(second["V1"].success_p)
    assert first["V1"].cost_p != second["V1"].cost_p
