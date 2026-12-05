"""Linux process isolation for trusted zero-cost harness command fixtures."""

import json
import os
import selectors
import subprocess
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from tempfile import TemporaryFile

from harness.ledger import AttemptLedger, Evaluation
from harness.offline import ProviderResult, run_next_offline

_MAX_OUTPUT = 1_048_576


class SandboxCommandFailed(RuntimeError):
    def __init__(self, exit_code: int):
        super().__init__("sandbox command failed")
        self.exit_code = exit_code


@dataclass(frozen=True)
class SandboxCommand:
    """A supervisor-selected command inside a sealed, non-secret root filesystem."""

    rootfs: Path
    argv: tuple[str, ...]

    def __post_init__(self):
        rootfs = self.rootfs.resolve(strict=True)
        if rootfs == rootfs.parent or not rootfs.is_dir():
            raise ValueError("sandbox requires a dedicated root filesystem")
        if (
            type(self.argv) is not tuple or not self.argv
            or any(type(arg) is not str or "\0" in arg for arg in self.argv)
            or not self.argv[0].startswith("/")
        ):
            raise ValueError("sandbox requires an absolute in-sandbox command")
        object.__setattr__(self, "rootfs", rootfs)

    def run(self, payload: bytes) -> bytes:
        """Run the command in a fresh sandbox and return its bounded stdout."""
        return _run(self, payload)


def _run(command: SandboxCommand, payload: bytes) -> bytes:
    # The supervisor must install this launcher and admit the rootfs.
    argv = (
        "/usr/bin/bwrap", "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent",
        "--new-session", "--clearenv", "--cap-drop", "ALL", "--ro-bind", str(command.rootfs), "/",
        "--dev", "/dev", "--proc", "/proc",
        "--size", "16777216", "--tmpfs", "/tmp",
        "--size", "16777216", "--tmpfs", "/work", "--chdir", "/work",
        "--", *command.argv,
    )
    deadline = time.monotonic() + 30
    with TemporaryFile() as request, selectors.DefaultSelector() as selector:
        request.write(payload)
        request.seek(0)
        with subprocess.Popen(
            argv, stdin=request, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env={},
        ) as process:
            output = bytearray()
            selector.register(process.stdout, selectors.EVENT_READ)
            try:
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0 or not selector.select(remaining):
                        raise TimeoutError("sandbox command timed out")
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    output.extend(chunk)
                    if len(output) > _MAX_OUTPUT:
                        raise ValueError("sandbox output exceeds byte limit")
                exit_code = process.wait(timeout=max(0, deadline - time.monotonic()))
                if exit_code != 0:
                    raise SandboxCommandFailed(exit_code)
            except BaseException:
                process.kill()
                raise
    return bytes(output)


def run_next_sandboxed(
    ledger: AttemptLedger,
    *,
    authorized: bool,
    provider: SandboxCommand,
    evaluator: SandboxCommand,
    workspace: Path,
):
    """Run an offline provider and evaluator in separate networkless sandboxes.

    The provider reads attempt JSON from stdin and writes artifact bytes.
    The evaluator reads a four-byte big-endian metadata length, attempt JSON,
    then artifact bytes, and writes an evaluation JSON object.
    Provider launch failure leaves the reservation unresolved. Evaluator
    launch failure retains the final cost and records an evaluation failure.
    """
    if provider == evaluator:
        raise ValueError("provider and evaluator must be separate commands")

    def provide(attempt, _workspace):
        return ProviderResult(0, _run(provider, json.dumps(asdict(attempt)).encode("utf-8")))

    def evaluate(attempt, artifact, _workspace):
        metadata = json.dumps(asdict(attempt)).encode("utf-8")
        request = len(metadata).to_bytes(4, "big") + metadata + artifact
        return Evaluation(**json.loads(_run(evaluator, request)))

    return run_next_offline(
        ledger, authorized=authorized, provider=provide, evaluator=evaluate, workspace=workspace,
    )
