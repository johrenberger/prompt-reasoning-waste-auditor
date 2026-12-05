"""Frozen benchmark dimensions, namespaces and held-out separation."""

from collections import Counter, defaultdict
from dataclasses import replace

import pytest

from scripts.audit import digest
from scripts.benchmark import Artifact, Benchmark


def artifact(label):
    return Artifact(label, digest(f"fixture:{label}"))


FROZEN = Benchmark(
    discovery=tuple(artifact(f"discovery-{i}") for i in range(20)),
    confirmation=tuple(artifact(f"confirmation-{i}") for i in range(20)),
    models=(artifact("model-a"), artifact("model-b")),
    monolithic=artifact("original"),
    hybrid=artifact("modular"),
    evaluator=artifact("evaluator"),
    seed=27,
    pairing_seed=38,
    confirmation_cost_cap_micros=10,
)


def test_exact_paired_design_reproducible_and_disjoint():
    plans = FROZEN.plans()
    assert plans == FROZEN.plans()
    assert set(plans) == {"discovery", "confirmation"}
    ids = set()
    for phase, rows in plans.items():
        assert len(rows) == 240
        assert {row["task"] for row in rows} == {task.label for task in getattr(FROZEN, phase)}
        blocks = defaultdict(list)
        for row in rows:
            blocks[row["task"], row["model"], row["repetition"]].append(row)
            assert row["run_id"] not in ids
            ids.add(row["run_id"])
        assert len(blocks) == 120
        assert Counter(row["repetition"] for row in rows) == {1: 80, 2: 80, 3: 80}
        for block in blocks.values():
            assert {row["variant"] for row in block} == {"monolithic", "hybrid"}
            assert {row["position"] for row in block} == {0, 1}


@pytest.mark.parametrize("change", [
    {"evaluator": artifact("another-evaluator")},
    {"hybrid": artifact("another-package")},
    {"pairing_seed": 39},
    {"models": (artifact("model-a"), artifact("model-c"))},
])
def test_frozen_changes_invalidate_run_namespaces(change):
    altered = replace(FROZEN, **change)
    assert altered.sha256 != FROZEN.sha256
    old_ids = {row["run_id"] for rows in FROZEN.plans().values() for row in rows}
    new_ids = {row["run_id"] for rows in altered.plans().values() for row in rows}
    assert old_ids.isdisjoint(new_ids)


@pytest.mark.parametrize("change,message", [
    ({"discovery": list(FROZEN.discovery)}, "frozen discovery tasks"),
    ({"discovery": FROZEN.discovery[:-1]}, "frozen discovery tasks"),
    ({"confirmation": (None,) + FROZEN.confirmation[1:]}, "frozen confirmation tasks"),
    ({"models": (FROZEN.models[0],) * 2}, "duplicate models"),
    ({"hybrid": Artifact("copy", FROZEN.monolithic.sha256)}, "distinct content"),
    ({"evaluator": None}, "frozen evaluator"),
    ({"confirmation": (FROZEN.discovery[0],) + FROZEN.confirmation[1:]}, "labels overlap"),
    ({"confirmation": (Artifact("copy", FROZEN.discovery[0].sha256),) + FROZEN.confirmation[1:]},
     "task content must be distinct"),
    ({"seed": True}, "invalid benchmark seed"),
    ({"confirmation_cost_cap_micros": True}, "frozen confirmation run cost cap"),
    ({"confirmation_cost_cap_micros": 0}, "frozen confirmation run cost cap"),
    ({"confirmation_cost_cap_micros": 2**53 + 1}, "frozen confirmation run cost cap"),
    ({"pairing_seed": -1}, "invalid benchmark seed"),
    ({"pairing_seed": 2**128}, "invalid benchmark seed"),
])
def test_invalid_design_fails_before_scheduling(change, message):
    with pytest.raises(ValueError, match=message):
        replace(FROZEN, **change)


@pytest.mark.parametrize("label,digest_value", [
    (None, "0" * 64), (" ", "0" * 64), ("a" * 257, "0" * 64),
    ("valid", None), ("valid", "A" * 64),
])
def test_invalid_artifacts(label, digest_value):
    with pytest.raises(ValueError):
        Artifact(label, digest_value)
