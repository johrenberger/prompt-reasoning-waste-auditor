"""One-sided paired task-cluster screening for frozen experiments."""

import math
from dataclasses import dataclass

import numpy as np
from scipy.special import logsumexp
from scipy.stats import t

if __package__:
    from .statistical_evidence import observed_metrics, paired_evidence
else:
    from statistical_evidence import observed_metrics, paired_evidence


@dataclass(frozen=True)
class Comparison:
    success_delta: float
    observed_savings: float | None
    success_p: float
    cost_p: float
    adjusted_p: float
    model_deltas: dict[str, float]
    passes_screen: bool


def _upper_tail(effect, contributions):
    """Student t approximation using one influence value per independent task."""
    standard_error = np.std(contributions, ddof=1) / math.sqrt(len(contributions))
    if not math.isfinite(standard_error) or standard_error <= 0:
        return 1.0
    return float(t.sf(float(effect) / float(standard_error), df=len(contributions) - 1))


def _cost_test(base_success, test_success, base_cost, test_cost):
    # Scale both arms by the same factor. P-values and relative savings
    # are invariant to this scaling.
    scale = max(base_cost.max(), test_cost.max())
    if scale == 0:
        return None, 1.0
    base_cost = base_cost / scale
    test_cost = test_cost / scale
    base_rate = base_success.mean()
    test_rate = test_success.mean()
    base_ratio = base_cost.mean() / base_rate
    test_ratio = test_cost.mean() / test_rate
    if base_ratio <= 0:
        return None, 1.0

    # Influence values for the difference between the two ratios of means.
    # Subtract arm values within task to preserve the paired covariance.
    influence = (base_cost - base_ratio * base_success) / base_rate
    influence -= (test_cost - test_ratio * test_success) / test_rate
    advantage = base_ratio - test_ratio
    return float(advantage / base_ratio), _upper_tail(advantage, influence)


def _bounded_mean_p(contributions):
    """Convert a fixed mixture of bounded-mean bets into a valid p-value."""
    if np.ptp(contributions) == 0:
        return 1.0
    # At the null, each factor has expectation <= 1. Independence gives
    # the same bound for each product and for their equally weighted mean.
    stakes = np.array([0.25, 0.5, 0.75, 0.95])
    log_products = np.log1p(stakes[:, None] * contributions).sum(axis=1)
    log_mean = logsumexp(log_products) - math.log(len(stakes))
    return math.exp(-max(0.0, log_mean))


def _bounded_cost_p(base_success, test_success, base_cost, test_cost, cost_cap):
    base_cost = base_cost / cost_cap
    test_cost = test_cost / cost_cap
    # Products across distinct tasks estimate products of the population
    # means. Symmetrize within each pair while keeping pairs disjoint.
    forward = base_cost[::2] * test_success[1::2] - test_cost[::2] * base_success[1::2]
    backward = base_cost[1::2] * test_success[::2] - test_cost[1::2] * base_success[::2]
    return _bounded_mean_p((forward + backward) / 2)


def _holm(joint_p):
    ranked = sorted(joint_p, key=lambda variant: (joint_p[variant], variant))
    adjusted = {}
    previous = 0.0
    for rank, variant in enumerate(ranked):
        previous = max(previous, min(1.0, (len(ranked) - rank) * joint_p[variant]))
        adjusted[variant] = previous
    return adjusted


def _clusters(arm, blocks):
    rates, costs = [], []
    for keys in blocks:
        metrics = observed_metrics(arm[key] for key in keys)
        rates.append(metrics.success_rate)
        costs.append(metrics.total_cost / metrics.runs)
    return np.array(rates), np.array(costs)


def screen_experiment(plan, outcomes, *, baseline="V0"):
    """Screen frozen candidates at alpha .05 with a five-point success margin.

    Uses a task-cluster t approximation and a delta-method ratio contrast.
    Evaluator provenance and held-out confirmation must be checked separately
    before any promotion. This function returns screening results only.
    """
    return _evaluate(plan, outcomes, baseline, cost_cap=None, pairing_seed=None)


def confirm_experiment(discovery_plan, plan, outcomes, *, cost_cap, pairing_seed, baseline="V0"):
    """Evaluate a held-out frozen experiment using finite-sample tests.

    The cap must be frozen before collection and enforced on the total cost
    of every run, including all attempts. Plans must use stable task IDs.
    Independently draw and freeze pairing_seed before task sampling. The
    caller supplies independent evaluator outcomes and i.i.d. tasks sampled
    from the intended deployment population.
    """
    if type(cost_cap) not in (int, float) or not 0 < cost_cap <= np.finfo(float).max:
        raise ValueError("invalid frozen run cost cap")
    if type(pairing_seed) is not int or not 0 <= pairing_seed < 2**128:
        raise ValueError("invalid frozen pairing seed")
    discovery_plan = tuple(discovery_plan)
    discovery_tasks = {row["task"] for row in discovery_plan}
    if not discovery_tasks:
        raise ValueError("discovery tasks required")
    plan = tuple(plan)
    if discovery_tasks.intersection(row["task"] for row in plan):
        raise ValueError("confirmation tasks overlap discovery")
    variants = {row["variant"] for row in plan}
    discovery_design = {
        (row["variant"], row["model"], row["repetition"])
        for row in discovery_plan if row["variant"] in variants
    }
    confirmation_design = {(row["variant"], row["model"], row["repetition"]) for row in plan}
    if confirmation_design != discovery_design:
        raise ValueError("confirmation changed the candidate, model or repetition design")
    return _evaluate(plan, outcomes, baseline, cost_cap, pairing_seed)


def _evaluate(plan, outcomes, baseline, cost_cap, pairing_seed):
    arms = paired_evidence(plan, outcomes, baseline=baseline)
    if cost_cap is not None and any(
        outcome.cost > cost_cap for arm in arms.values() for outcome in arm.values()
    ):
        raise ValueError("outcome exceeds frozen run cost cap")
    by_task = {}
    by_model = {}
    for key in sorted(arms[baseline]):
        task, model, repetition = key
        by_task.setdefault(task, []).append(key)
        by_model.setdefault(model, []).append(key)
    blocks = list(by_task.values())
    design = [key[1:] for key in blocks[0]]
    if any([key[1:] for key in keys] != design for keys in blocks):
        raise ValueError("inconsistent model and repetition design across tasks")
    if len(blocks) < 20:
        raise ValueError("at least 20 paired tasks required")

    if cost_cap is not None:
        if len(blocks) % 2:
            raise ValueError("confirmation requires an even task count")
        order = np.random.default_rng(pairing_seed).permutation(len(blocks))
        blocks = [blocks[index] for index in order]

    base_arm = arms[baseline]
    base_success, base_cost = _clusters(base_arm, blocks)
    critical_baseline = any(row.critical_violation for row in base_arm.values())
    comparisons = {}
    joint_p = {}
    for variant, arm in arms.items():
        if variant == baseline:
            continue
        test_success, test_cost = _clusters(arm, blocks)
        differences = test_success - base_success
        delta = float(differences.mean())
        model_deltas = {
            model: float(np.mean([
                int(arm[key].verified_success) - int(base_arm[key].verified_success)
                for key in keys
            ]))
            for model, keys in by_model.items()
        }
        success_p = cost_p = 1.0
        savings = None
        # Sparse success denominators also make the ratio linearization unreliable.
        if min(np.count_nonzero(base_success), np.count_nonzero(test_success)) >= 5:
            success_p = _upper_tail(delta + 0.05, differences)
            savings, cost_p = _cost_test(base_success, test_success, base_cost, test_cost)
            if cost_cap is not None:
                success_p = _bounded_mean_p((differences + 0.05) / 1.05)
                cost_p = _bounded_cost_p(base_success, test_success, base_cost, test_cost, cost_cap)
        joint_p[variant] = max(success_p, cost_p)
        critical = critical_baseline or any(row.critical_violation for row in arm.values())
        comparisons[variant] = (delta, savings, success_p, cost_p, model_deltas, critical)

    adjusted = _holm(joint_p)
    return {
        variant: Comparison(
            delta, savings, success_p, cost_p, adjusted[variant], model_deltas,
            adjusted[variant] <= 0.05 and savings is not None and savings >= 0.15
            and min(model_deltas.values()) >= -0.05 and not critical,
        )
        for variant, (delta, savings, success_p, cost_p, model_deltas, critical)
        in comparisons.items()
    }
