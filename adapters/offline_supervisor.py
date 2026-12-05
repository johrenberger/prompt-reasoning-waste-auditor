"""Run pinned host fixtures with zero spend inside the networkless sandbox."""

import hashlib
from dataclasses import dataclass
from pathlib import Path

from adapters.contracts import ModelPin
from adapters.supervised import HostCapture, HostRequest
from harness.sandbox import SandboxCommand, SandboxCommandFailed


@dataclass(frozen=True)
class OfflineSupervisor:
    """A supervisor for sealed fixture roots with no provider credentials.

    The caller supplies a root sealed for the lifetime of the supervisor and
    its independently verified fixture model/configuration pin. The root
    must contain the complete runtime, including the pinned entrypoint.
    """

    rootfs: Path
    effective: ModelPin

    def __call__(self, request: HostRequest) -> HostCapture:
        if request.attempt.max_cost_micros != 0:
            raise ValueError("offline supervisor requires a zero-cost attempt")
        request.expected.verify(self.effective)

        command = SandboxCommand(self.rootfs, request.argv)
        relative = Path(request.argv[0].lstrip("/"))
        if ".." in relative.parts or relative.parts[:1] in {("dev",), ("proc",), ("tmp",), ("work",)}:
            raise ValueError("fixture executable path crosses a sandbox mount or parent directory")
        executable = command.rootfs / relative
        # Launch the same root-relative path that was hashed. Host-side
        # symlink resolution can differ after Bubblewrap changes the root.
        if executable.resolve(strict=True) != executable or not executable.is_file():
            raise ValueError("fixture executable must be a file inside the sealed root")
        digest = hashlib.sha256()
        with executable.open("rb") as stream:
            for block in iter(lambda: stream.read(65_536), b""):
                digest.update(block)
        if digest.hexdigest() != request.executable_sha256:
            raise ValueError("fixture executable digest differs from the frozen pin")

        try:
            output = command.run(request.stdin)
        except SandboxCommandFailed as exc:
            return HostCapture(0, exc.exit_code, self.effective, True, request.executable_sha256, None)
        try:
            stdout = output.decode("utf-8")
        except UnicodeDecodeError:
            stdout = None
        return HostCapture(0, 0, self.effective, True, request.executable_sha256, stdout)
