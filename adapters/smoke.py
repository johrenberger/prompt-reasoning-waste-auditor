"""Signed, single-attempt-per-host authorization for live smoke testing."""

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

from adapters.supervised import HostAttempt, HostCapture, HostPlan, HostRequest, run_next_host
from harness.ledger import AttemptLedger
from harness.plan import Attempt, Budget, preflight


@dataclass(frozen=True)
class SmokeBatch:
    plan: HostPlan
    ledger_path: Path
    supervisor_sha256: str
    per_attempt_micros: int
    total_micros: int

    def __post_init__(self):
        if (
            type(self.plan) is not HostPlan or len(self.plan.invocations) != 3
            or {entry.host for entry in self.plan.invocations} != {"codex", "claude_code", "openclaw"}
        ):
            raise ValueError("smoke batch requires exactly one run per supported host")
        if not self.ledger_path.is_absolute() or self.ledger_path != self.ledger_path.resolve():
            raise ValueError("smoke ledger path must be absolute and canonical")
        if type(self.supervisor_sha256) is not str or not re.fullmatch("[0-9a-f]{64}", self.supervisor_sha256):
            raise ValueError("invalid smoke supervisor digest")
        preflight(self.attempts, budget=self.budget)

    @property
    def attempts(self) -> tuple[Attempt, ...]:
        return tuple(
            Attempt(entry.run_id, 1, self.per_attempt_micros)
            for entry in sorted(self.plan.invocations, key=lambda entry: entry.host)
        )

    @property
    def budget(self) -> Budget:
        return Budget(3, self.total_micros)

    def approval_payload(self) -> bytes:
        """Bind an operator signature to the exact plan, ledger, supervisor and limits."""
        return json.dumps([
            "auditor-live-smoke-v1", self.plan.sha256, str(self.ledger_path), self.supervisor_sha256,
            self.budget.max_attempts, self.per_attempt_micros, self.total_micros,
        ], separators=(",", ":")).encode("utf-8")


def run_next_smoke(
    batch: SmokeBatch,
    *,
    trusted_key: bytes,
    signature: bytes,
    configured_supervisor_sha256: str,
    supervisor: Callable[[HostRequest], HostCapture],
) -> HostAttempt | None:
    """Verify the operator grant before opening the ledger or reserving work.

    The trusted caller supplies the public key and effective supervisor
    identity independently of the request. The supervisor enforces isolation
    and cost ceilings before dispatch. Keep the signed ledger path and its
    directory under supervisor control throughout the batch.
    """
    if type(batch) is not SmokeBatch:
        raise ValueError("validated smoke batch required")
    Ed25519PublicKey.from_public_bytes(trusted_key).verify(signature, batch.approval_payload())
    if configured_supervisor_sha256 != batch.supervisor_sha256:
        raise ValueError("configured supervisor differs from the signed smoke approval")

    ledger = AttemptLedger(
        batch.ledger_path, batch.attempts, budget=batch.budget, manifest_sha256=batch.plan.sha256,
    )
    return run_next_host(ledger, authorized=True, plan=batch.plan, supervisor=supervisor)
