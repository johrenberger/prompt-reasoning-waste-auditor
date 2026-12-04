"""Exercise the harness with trusted, zero-cost provider and evaluator fixtures."""

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

from harness.ledger import AttemptLedger, Receipt
from harness.plan import Attempt


@dataclass(frozen=True)
class ProviderResult:
    cost_micros: int
    artifact: bytes | None


@dataclass(frozen=True)
class Evaluation:
    verified_success: bool
    critical_violation: bool

    def __post_init__(self):
        if type(self.verified_success) is not bool or type(self.critical_violation) is not bool:
            raise ValueError("evaluation flags must be boolean")


@dataclass(frozen=True)
class OfflineResult:
    receipt: Receipt
    evaluation: Evaluation | None


def run_next_offline(
    ledger: AttemptLedger,
    *,
    authorized: bool,
    provider: Callable[[Attempt, Path], ProviderResult],
    evaluator: Callable[[Attempt, bytes, Path], Evaluation],
    workspace: Path,
) -> OfflineResult | None:
    """Run one explicitly authorized fixture attempt from a zero-cost plan.

    Trusted callbacks get separate fresh scratch directories. Only the artifact
    bytes cross the boundary. These directories are not a process sandbox.
    A provider exception leaves the reservation pending for reconciliation.
    A final cost is persisted before evaluation, including for provider failure.
    """
    if authorized is not True:
        raise ValueError("explicit offline authorization required")
    if ledger.reserved_cost_micros != 0:
        raise ValueError("offline execution requires a zero-cost plan")
    if provider is evaluator:
        raise ValueError("provider and evaluator must be separate fixtures")

    with TemporaryDirectory(prefix="provider-", dir=workspace) as directory:
        attempt = ledger.reserve_next()
        if attempt is None:
            return None
        provided = provider(attempt, Path(directory))
        receipt = ledger.record_cost(attempt, cost_micros=provided.cost_micros)
    if receipt.over_ceiling or provided.artifact is None:
        return OfflineResult(receipt, None)
    if type(provided.artifact) is not bytes:
        raise ValueError("provider artifact must be bytes")
    with TemporaryDirectory(prefix="evaluator-", dir=workspace) as directory:
        evaluation = evaluator(attempt, provided.artifact, Path(directory))
    if not isinstance(evaluation, Evaluation):
        raise ValueError("invalid evaluator result")
    return OfflineResult(receipt, evaluation)
