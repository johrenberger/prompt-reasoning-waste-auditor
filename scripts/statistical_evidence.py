"""Validate complete paired evidence and compute observed outcome metrics."""

import math
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Outcome:
    run_id: str
    verified_success: bool
    cost: float
    critical_violation: bool


@dataclass(frozen=True)
class Metrics:
    runs: int
    successes: int
    total_cost: float
    critical_violations: int

    @property
    def success_rate(self):
        return self.successes / self.runs

    @property
    def cost_per_success(self):
        return self.total_cost / self.successes if self.successes else None


def paired_evidence(plan, outcomes, *, baseline="V0"):
    """Return metrics by variant and (task, model, repetition) for a frozen plan.

    Each outcome summarizes one scheduled run. Cost must include all attempts
    for that run. The caller must supply independently verified outcomes and
    the original plan. An absent outcome blocks analysis of the entire plan.
    """
    runs = {}
    for row in plan:
        run_id = row["run_id"]
        block = (row["task"], row["model"], row["repetition"])
        if run_id in runs:
            raise ValueError("duplicate planned run ID")
        runs[run_id] = (row["variant"], block)

    variants = {}
    for variant, block in runs.values():
        blocks = variants.setdefault(variant, {})
        if block in blocks:
            raise ValueError("duplicate planned variant within block")
        blocks[block] = None
    if baseline not in variants or len(variants) < 2:
        raise ValueError("baseline and treatment required")
    baseline_blocks = variants[baseline].keys()
    if any(blocks.keys() != baseline_blocks for blocks in variants.values()):
        raise ValueError("unpaired plan")

    seen = set()
    for outcome in outcomes:
        if outcome.run_id not in runs or outcome.run_id in seen:
            raise ValueError("unknown or duplicate outcome run ID")
        if type(outcome.verified_success) is not bool or type(outcome.critical_violation) is not bool:
            raise ValueError("outcome flags must be boolean")
        if type(outcome.cost) not in (int, float) or not 0 <= outcome.cost <= sys.float_info.max:
            raise ValueError("invalid outcome cost")
        variant, block = runs[outcome.run_id]
        variants[variant][block] = outcome
        seen.add(outcome.run_id)
    if len(seen) != len(runs):
        raise ValueError("missing outcomes")
    return variants


def observed_metrics(outcomes):
    """Summarize an arm or model stratum, including unsuccessful run costs."""
    outcomes = tuple(outcomes)
    if not outcomes:
        raise ValueError("empty evidence")
    try:
        total_cost = math.fsum(outcome.cost for outcome in outcomes)
    except OverflowError as exc:
        raise ValueError("total cost exceeds numeric range") from exc
    return Metrics(
        runs=len(outcomes),
        successes=sum(outcome.verified_success for outcome in outcomes),
        total_cost=total_cost,
        critical_violations=sum(outcome.critical_violation for outcome in outcomes),
    )
