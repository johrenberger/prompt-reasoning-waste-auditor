"""Authorization, host command construction, and durable supervised dispatch."""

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
class HostRequest:
    host: str
    attempt: Attempt
    expected: ModelPin
    argv: tuple[str, ...]
    stdin: bytes = field(repr=False)


@dataclass(frozen=True)
class HostCapture:
    """Terminal facts attested by the trusted execution supervisor."""

    cost_micros: int
    exit_code: int
    effective: ModelPin
    fresh_session: bool
    stdout: str = field(repr=False)


@dataclass(frozen=True)
class HostAttempt:
    receipt: Receipt
    exit_code: int
    usage: Tokens | None


def run_next_host(
    ledger: AttemptLedger,
    *,
    authorized: bool,
    host: str,
    executable: Path,
    expected: ModelPin,
    prompt: str,
    supervisor: Callable[[HostRequest], HostCapture],
) -> HostAttempt | None:
    """Request one host attempt through a trusted supervisor.

    The supervisor must isolate the host, attest effective model and config,
    disable fallbacks, and enforce the attempt's hard spending ceiling before
    invoking the host. The supervisor also limits execution time and output
    while collecting it. A missing terminal receipt blocks subsequent
    reservations. The ledger stores no raw prompt or stdout.
    """
    if authorized is not True:
        raise ValueError("explicit host execution authorization required")
    if host not in _COMMANDS:
        raise ValueError("unsupported host")
    if not executable.is_absolute():
        raise ValueError("supervisor executable path must be absolute")
    if type(expected) is not ModelPin or expected.model_id.startswith("-") or "\0" in expected.model_id:
        raise ValueError("valid supervisor model pin required")
    if type(prompt) is not str or not prompt.strip():
        raise ValueError("host prompt must be nonempty text")
    payload = prompt.encode("utf-8")
    if len(payload) > 4_194_304:
        raise ValueError("host prompt exceeds byte limit")

    argv = (str(executable), *_COMMANDS[host], "--model", expected.model_id)
    if host == "codex":
        argv += ("-",)
    attempt = ledger.reserve_next()
    if attempt is None:
        return None
    try:
        capture = supervisor(HostRequest(host, attempt, expected, argv, payload))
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
    expected.verify(capture.effective)
    if type(capture.stdout) is not str or len(capture.stdout) > _MAX_STREAM:
        raise ValueError("host telemetry exceeds stream limit or is not text")

    if host == "codex":
        usage = codex.read_usage(capture.stdout.splitlines(), expected=expected, observed=capture.effective)
    else:
        adapter = claude_code if host == "claude_code" else openclaw
        usage = adapter.read_usage(capture.stdout, expected=expected, observed=capture.effective)
    return HostAttempt(receipt, capture.exit_code, usage)
