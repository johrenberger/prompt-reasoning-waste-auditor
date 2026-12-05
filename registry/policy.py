"""Canonical conditional policy for applying approved utility evidence."""

import hashlib
import json
from dataclasses import dataclass


@dataclass(frozen=True)
class Policy:
    allowed_models: tuple[str, ...]
    required_tags: tuple[str, ...] = ()

    def __post_init__(self):
        if not self.allowed_models:
            raise ValueError("policy requires at least one model")
        for values in (self.allowed_models, self.required_tags):
            if type(values) is not tuple or any(type(value) is not str or not value.strip() for value in values):
                raise ValueError("policy values must be nonempty strings in a tuple")
            if len(set(values)) != len(values):
                raise ValueError("policy values must be unique")

    @property
    def sha256(self) -> str:
        payload = json.dumps(
            ["utility-policy-v1", sorted(self.allowed_models), sorted(self.required_tags)],
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def allows(self, model_id: str, task_tags: frozenset[str]) -> bool:
        return (
            type(model_id) is str
            and model_id in self.allowed_models
            and type(task_tags) is frozenset
            and all(type(tag) is str for tag in task_tags)
            and task_tags.issuperset(self.required_tags)
        )
