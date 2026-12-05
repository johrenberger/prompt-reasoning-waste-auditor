"""Authorization, host command construction, and durable supervised dispatch."""

import hashlib
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from adapters import claude_code, codex, openclaw
from adapters.contracts import ModelPin, Tokens
from harness.ledger import AttemptLedger, Receipt
from harness.plan import Attempt

_COMMANDS = {
    "codex": ("-a", "never", "exec", "--sandbox", "read-only", "--json", "--ephemeral"),
    "claude_code": ("--restricted", "-p", "--output-format", "json", "--no-session-persistence"),
    "openclaw": ("agent", "exec", "--json", "--message-file", "-"),
}
_MAX_STREAM = 8_388_608


@dataclass(frozen=True)
class HostInvocation:
    run_id: str
    host: str
    executable: Path
    executable_sha256: str
    expected: ModelPin
    prompt: str = field(repr=False)
    argv: tuple[str, ...] = field(init=False)

    def __post_init__(self):
        if type(self.run_id) is not str or not self.run_id:
            raise ValueError("host invocation requires a run ID")
        if self.host not in _COMMANDS:
            raise ValueError("unsupported host")
        if not self.executable.is_absolute():
            raise ValueError("supervisor executable path must be absolute")
        if type(self.executable_sha256) is not str or not re.fullmatch("[0-9a-f]{64}", self.executable_sha256):
            raise ValueError("invalid executable SHA-256 pin")
        if type(self.expected) is not ModelPin or self.expected.model_id.startswith("-") or "\0" in self.expected.model_id:
            raise ValueError("valid supervisor model pin required")
        if type(self.prompt) is not str or not self.prompt.strip():
            raise ValueError("host prompt must be nonempty text")
        if len(self.stdin) > 4_194_304:
            raise ValueError("host prompt exceeds byte limit")
        argv = (str(self.executable), *_COMMANDS[self.host], "--model", self.expected.model_id)
        if self.host == "codex":
            argv += ("-",)
        object.__setattr__(self, "argv", argv)

    @property
    def stdin(self) -> bytes:
        return self.prompt.encode("utf-8")

@dataclass(frozen=True)
class HostPlan:
    invocations: tuple[HostInvocation, ...]
    sha256: str = field(init=False)

    def __post_init__(self):
        if type(self.invocations) is not tuple or not self.invocations:
            raise ValueError("host plan requires a nonempty immutable invocation list")
        if any(type(invocation) is not HostInvocation for invocation in self.invocations):
            raise ValueError("invalid host invocation")
        if len({invocation.run_id for invocation in self.invocations}) != len(self.invocations):
            raise ValueError("duplicate run ID in host plan")

        rows = [
            (entry.run_id, entry.host, entry.argv, entry.executable_sha256,
             entry.expected.config_sha256, hashlib.sha256(entry.stdin).hexdigest())
            for entry in sorted(self.invocations, key=lambda entry: entry.run_id)
        ]
        content = json.dumps(["host-plan-v1", rows], separators=(",", ":")).encode("utf-8")
        digest = hashlib.sha256(content).hexdigest()
        object.__setattr__(self, "sha256", digest)


@dataclass(frozen=True)
class HostRequest:
    host: str
    attempt: Attempt
    expected: ModelPin
    argv: tuple[str, ...]
    executable_sha256: str
    stdin: bytes = field(repr=False)


@dataclass(frozen=True)
class HostCapture:
    """Terminal facts attested by the trusted execution supervisor."""

    cost_micros: int
    exit_code: int
    effective: ModelPin
    fresh_session: bool
    executable_sha256: str
    stdout: str | None = field(repr=False)


@dataclass(frozen=True)
class HostAttempt:
    receipt: Receipt
    exit_code: int
    usage: Tokens | None


def run_next_host(
    ledger: AttemptLedger,
    *,
    authorized: bool,
    plan: HostPlan,
    supervisor: Callable[[HostRequest], HostCapture],
) -> HostAttempt | None:
    """Request one host attempt through a trusted supervisor.

    The supervisor must verify the executable digest, isolate the host,
    attest effective model and config,
    disable fallbacks, and enforce the attempt's hard spending ceiling before
    invoking the host. The supervisor also limits execution time and output
    while collecting it. A missing terminal receipt blocks subsequent
    reservations. The ledger stores no raw prompt or stdout.
    """
    if authorized is not True:
        raise ValueError("explicit host execution authorization required")
    if type(plan) is not HostPlan:
        raise ValueError("validated host manifest required")
    invocations = {entry.run_id: entry for entry in plan.invocations}
    if invocations.keys() != ledger.run_ids:
        raise ValueError("host manifest must cover exactly the scheduled runs")
    attempt = ledger.reserve_next(manifest_sha256=plan.sha256)
    if attempt is None:
        return None
    invocation = invocations[attempt.run_id]
    host, expected = invocation.host, invocation.expected
    try:
        capture = supervisor(HostRequest(
            host, attempt, expected, invocation.argv, invocation.executable_sha256, invocation.stdin,
        ))
    except Exception:
        raise RuntimeError("host supervisor did not report a terminal receipt") from None
    if type(capture) is not HostCapture:
        raise ValueError("invalid terminal host receipt")

    receipt = ledger.record_cost(attempt, cost_micros=capture.cost_micros)
    if type(capture.exit_code) is not int:
        raise ValueError("invalid host exit code")
    if receipt.over_ceiling or capture.exit_code != 0:
        return HostAttempt(receipt, capture.exit_code, None)
    if capture.fresh_session is not True:
        raise ValueError("supervisor did not attest a fresh host session")
    if capture.executable_sha256 != invocation.executable_sha256:
        raise ValueError("effective executable differs from the frozen pin")
    expected.verify(capture.effective)
    if type(capture.stdout) is not str or len(capture.stdout) > _MAX_STREAM:
        raise ValueError("host telemetry exceeds stream limit or is not text")

    if host == "codex":
        usage = codex.read_usage(capture.stdout.splitlines(), expected=expected, observed=capture.effective)
    else:
        adapter = claude_code if host == "claude_code" else openclaw
        usage = adapter.read_usage(capture.stdout, expected=expected, observed=capture.effective)
    return HostAttempt(receipt, capture.exit_code, usage)
