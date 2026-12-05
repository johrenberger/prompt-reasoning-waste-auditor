"""Freeze the monolithic-versus-hybrid benchmark without dispatching runs."""

import json
import re
from dataclasses import asdict, dataclass

from scripts.audit import digest, schedule


@dataclass(frozen=True)
class Artifact:
    label: str
    sha256: str

    def __post_init__(self):
        if type(self.label) is not str or not self.label.strip() or len(self.label) > 256:
            raise ValueError("benchmark artifact label must be nonempty and at most 256 characters")
        if type(self.sha256) is not str or not re.fullmatch("[0-9a-f]{64}", self.sha256):
            raise ValueError("benchmark artifact digest must be lowercase SHA-256 hex")


def _validate_artifacts(values, count, name):
    if type(values) is not tuple or len(values) != count or any(type(value) is not Artifact for value in values):
        raise ValueError(f"expected {count} frozen {name}")
    if len({value.label for value in values}) != count:
        raise ValueError(f"duplicate {name} labels")


@dataclass(frozen=True)
class Benchmark:
    discovery: tuple[Artifact, ...]
    confirmation: tuple[Artifact, ...]
    models: tuple[Artifact, ...]
    monolithic: Artifact
    hybrid: Artifact
    evaluator: Artifact
    seed: int
    pairing_seed: int
    confirmation_cost_cap_micros: int

    def __post_init__(self):
        _validate_artifacts(self.discovery, 20, "discovery tasks")
        _validate_artifacts(self.confirmation, 20, "confirmation tasks")
        _validate_artifacts(self.models, 2, "models")
        architectures = (self.monolithic, self.hybrid)
        _validate_artifacts(architectures, 2, "architectures")
        if self.monolithic.sha256 == self.hybrid.sha256:
            raise ValueError("benchmark architectures must have distinct content")
        if type(self.evaluator) is not Artifact:
            raise ValueError("frozen evaluator required")
        all_tasks = self.discovery + self.confirmation
        if len({task.label for task in all_tasks}) != len(all_tasks):
            raise ValueError("discovery and confirmation task labels overlap")
        if len({task.sha256 for task in all_tasks}) != len(all_tasks):
            raise ValueError("task content must be distinct across both cohorts")
        for seed in (self.seed, self.pairing_seed):
            if type(seed) is not int or not 0 <= seed < 2**128:
                raise ValueError("invalid benchmark seed")
        if type(self.confirmation_cost_cap_micros) is not int or not 0 < self.confirmation_cost_cap_micros <= 2**53:
            raise ValueError("invalid frozen confirmation run cost cap")

    @property
    def sha256(self):
        frozen = json.dumps(["auditor-self-benchmark-v1", asdict(self)], sort_keys=True, separators=(",", ":"))
        return digest(frozen)

    def plans(self):
        """Return separate planning schedules for discovery and confirmation.

        Each schedule contains 240 runs. Budget approval and execution are
        separate from planning. The pairing seed must be independently drawn
        and frozen before held-out task sampling.
        """
        models = [model.label for model in self.models]
        return {
            phase: schedule(
                [task.label for task in tasks], models, ["monolithic", "hybrid"], 3, self.seed,
                max_runs=240, experiment_id=f"{self.sha256}:{phase}",
            )
            for phase, tasks in (("discovery", self.discovery), ("confirmation", self.confirmation))
        }
