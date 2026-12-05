"""Reproducible discovery and held-out reports for the frozen self-benchmark."""

import hashlib
import json
import re
from collections.abc import Iterable
from dataclasses import asdict, dataclass

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from scripts.audit import digest
from scripts.benchmark import Benchmark
from scripts.statistical_acceptance import confirm_experiment, screen_experiment
from scripts.statistical_evidence import Outcome, observed_metrics

_TOKEN_FIELDS = ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_tokens", "cache_write_tokens")


@dataclass(frozen=True)
class Measurement:
    """One independently evaluated run with costs from every attempt."""

    run_id: str
    verified_success: bool
    critical_violation: bool
    model_cost_micros: int
    tool_cost_micros: int
    elapsed_ms: int
    tool_calls: int
    input_tokens: int | None = None
    output_tokens: int | None = None
    cached_input_tokens: int | None = None
    reasoning_tokens: int | None = None
    cache_write_tokens: int | None = None

    def __post_init__(self):
        if type(self.run_id) is not str or not self.run_id:
            raise ValueError("run ID required")
        if type(self.verified_success) is not bool or type(self.critical_violation) is not bool:
            raise ValueError("evaluation flags must be boolean")
        for name in ("model_cost_micros", "tool_cost_micros", "elapsed_ms", "tool_calls"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")
        if self.model_cost_micros + self.tool_cost_micros > 2**53:
            raise ValueError("run cost exceeds exact integer range for statistical analysis")
        for name in _TOKEN_FIELDS:
            value = getattr(self, name)
            if value is not None and (type(value) is not int or value < 0):
                raise ValueError(f"{name} must be a nonnegative integer or unavailable")
        for detail, total in (
            (self.cached_input_tokens, self.input_tokens), (self.reasoning_tokens, self.output_tokens),
        ):
            if detail is not None and total is not None and detail > total:
                raise ValueError("token detail exceeds its inclusive total")

    def outcome(self) -> Outcome:
        return Outcome(
            self.run_id, self.verified_success, self.model_cost_micros + self.tool_cost_micros,
            self.critical_violation,
        )


def _phase_evidence(plan, rows):
    expected_ids = {row["run_id"] for row in plan}
    observed = {}
    for row in rows:
        if type(row) is not Measurement or row.run_id not in expected_ids or row.run_id in observed:
            raise ValueError("unexpected, duplicate, or invalid benchmark measurement")
        observed[row.run_id] = row
    if observed.keys() != expected_ids:
        raise ValueError("benchmark measurements are incomplete")
    return [observed[row["run_id"]] for row in plan]


def _summary(plan, rows):
    by_arm = {}
    for slot, measurement in zip(plan, rows):
        key = (slot["variant"], slot["model"])
        by_arm.setdefault(key, []).append(measurement)
    output = {}
    for (variant, model), group in sorted(by_arm.items()):
        metric = observed_metrics(row.outcome() for row in group)
        counts = {}
        for name in _TOKEN_FIELDS:
            values = [getattr(row, name) for row in group]
            counts[name] = sum(values) if all(value is not None for value in values) else None
        output.setdefault(variant, {})[model] = {
            "runs": metric.runs,
            "verified_successes": metric.successes,
            "critical_violations": metric.critical_violations,
            "model_cost_micros": sum(row.model_cost_micros for row in group),
            "tool_cost_micros": sum(row.tool_cost_micros for row in group),
            "cost_per_verified_success_micros": metric.cost_per_success,
            "elapsed_ms": sum(row.elapsed_ms for row in group),
            "tool_calls": sum(row.tool_calls for row in group),
            "tokens": counts,
        }
    return output


@dataclass(frozen=True)
class Reconciliations:
    discovery: str
    confirmation: str

    def __post_init__(self):
        for value in (self.discovery, self.confirmation):
            if type(value) is not str or not re.fullmatch("[0-9a-f]{64}", value):
                raise ValueError("invalid benchmark reconciliation digest")
        if self.discovery == self.confirmation:
            raise ValueError("benchmark phase reconciliation digests must be distinct")


def report_approval_payload(
    benchmark_sha256: str, measurement_sha256: str, *, reconciliations: Reconciliations | None = None,
) -> bytes:
    """Bind the reviewer's observation attestation to the exact report inputs."""
    if reconciliations is None:
        payload = ["auditor-benchmark-observed-v1", benchmark_sha256, measurement_sha256]
    else:
        if type(reconciliations) is not Reconciliations:
            raise ValueError("validated benchmark reconciliations required")
        payload = [
            "auditor-benchmark-observed-v2", benchmark_sha256, measurement_sha256,
            reconciliations.discovery, reconciliations.confirmation,
        ]
    return json.dumps(payload, separators=(",", ":")).encode("utf-8")


def report_json(
    benchmark: Benchmark, discovery: Iterable[Measurement], confirmation: Iterable[Measurement],
    *, synthetic: bool, trusted_key: bytes | None = None, signature: bytes | None = None,
    reconciliations: Reconciliations | None = None,
) -> str:
    """Report frozen, independently evaluated outcomes in canonical JSON.

    The supervisor provisions the independent review key separately from
    measurements and the signature. Results grant no promotion authority.
    """
    if type(synthetic) is not bool:
        raise ValueError("benchmark evidence kind must be explicit")
    plans = benchmark.plans()
    discovery_plan, confirmation_plan = plans["discovery"], plans["confirmation"]
    observed = {
        "discovery": _phase_evidence(discovery_plan, discovery),
        "confirmation": _phase_evidence(confirmation_plan, confirmation),
    }
    evidence_json = json.dumps(
        {phase: [asdict(row) for row in rows] for phase, rows in observed.items()},
        sort_keys=True, separators=(",", ":"),
    )
    benchmark_sha256, measurement_sha256 = benchmark.sha256, digest(evidence_json)
    payload = report_approval_payload(benchmark_sha256, measurement_sha256, reconciliations=reconciliations)
    attestation = None
    if not synthetic:
        if type(trusted_key) is not bytes or type(signature) is not bytes:
            raise ValueError("observed benchmark evidence requires a trusted signature")
        Ed25519PublicKey.from_public_bytes(trusted_key).verify(
            signature, payload,
        )
        attestation = {
            "review_key_sha256": hashlib.sha256(trusted_key).hexdigest(),
            "signature_hex": signature.hex(),
        }
    screen = screen_experiment(
        discovery_plan, [row.outcome() for row in observed["discovery"]], baseline="monolithic",
    )["hybrid"]
    confirm = confirm_experiment(
        discovery_plan, confirmation_plan, [row.outcome() for row in observed["confirmation"]],
        cost_cap=benchmark.confirmation_cost_cap_micros, pairing_seed=benchmark.pairing_seed,
        baseline="monolithic",
    )["hybrid"]
    validated_savings = None
    if not synthetic and reconciliations is not None and screen.passes_screen and confirm.passes_screen:
        validated_savings = confirm.observed_savings
    report = {
        "version": 2,
        "benchmark_sha256": benchmark_sha256,
        "measurement_sha256": measurement_sha256,
        "synthetic": synthetic,
        "review_attestation": attestation,
        "reconciliations": asdict(reconciliations) if reconciliations is not None else None,
        "validated_savings_fraction": validated_savings,
        "discovery": {"comparison": asdict(screen), "by_model": _summary(discovery_plan, observed["discovery"])},
        "confirmation": {
            "comparison": asdict(confirm),
            "by_model": _summary(confirmation_plan, observed["confirmation"]),
        },
    }
    return json.dumps(report, sort_keys=True, separators=(",", ":"), allow_nan=False)
