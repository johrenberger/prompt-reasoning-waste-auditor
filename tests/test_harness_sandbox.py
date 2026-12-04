"""Sandbox launch contract and offline integration tests."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from harness import sandbox
from harness.ledger import Assessment, AttemptLedger, Evaluation
from harness.plan import Attempt, Budget
from harness.sandbox import SandboxCommand, run_next_sandboxed


def test_validates_rootfs_and_command(tmp_path):
    with pytest.raises(ValueError, match="dedicated root"):
        SandboxCommand(Path("/"), ("/bin/true",))
    with pytest.raises(ValueError, match="absolute"):
        SandboxCommand(tmp_path, ("true",))
    with pytest.raises(ValueError, match="absolute"):
        SandboxCommand(tmp_path, ())
    with pytest.raises(ValueError, match="absolute"):
        SandboxCommand(tmp_path, ("/provider", 1))
    with pytest.raises(ValueError, match="absolute"):
        SandboxCommand(tmp_path, ("/provider", "a\0b"))
    assert SandboxCommand(tmp_path, ("/bin/true",)).rootfs == tmp_path.resolve()


def test_subprocess_transport_and_launch_profile(tmp_path, monkeypatch):
    popen = subprocess.Popen
    calls = []

    def launch(argv, **options):
        calls.append((argv, options))
        # Exercise the real pipe/timeout mechanics with a trusted user-space
        # fixture. This substitutes the kernel namespace launcher in unit tests.
        return popen(
            [sys.executable, "-c", "import sys; sys.stdout.buffer.write(sys.stdin.buffer.read())"],
            **options,
        )

    monkeypatch.setattr(sandbox.subprocess, "Popen", launch)
    command = SandboxCommand(tmp_path, ("/provider",))
    payload = b"artifact"
    assert sandbox._run(command, payload) == payload
    argv, options = calls[0]
    assert argv[0] == "/usr/bin/bwrap"
    assert {"--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent", "--clearenv"} <= set(argv)
    assert argv[argv.index("--ro-bind") + 1:argv.index("--ro-bind") + 3] == (str(tmp_path), "/")
    assert argv[-2:] == ("--", "/provider")
    assert options["env"] == {} and options["stderr"] == subprocess.DEVNULL


@pytest.mark.parametrize("program,error", [
    ("raise SystemExit(2)", RuntimeError),
    ("print('x'*100)", ValueError),
])
def test_subprocess_fails_closed(tmp_path, monkeypatch, program, error):
    popen = subprocess.Popen
    monkeypatch.setattr(
        sandbox.subprocess, "Popen", lambda _, **kw: popen([sys.executable, "-c", program], **kw),
    )
    monkeypatch.setattr(sandbox, "_MAX_OUTPUT", 10)
    with pytest.raises(error):
        sandbox._run(SandboxCommand(tmp_path, ("/provider",)), b"")


def test_bounded_sandbox_wait(tmp_path, monkeypatch):
    popen = subprocess.Popen
    monkeypatch.setattr(
        sandbox.subprocess, "Popen",
        lambda _, **kw: popen([sys.executable, "-c", "import time; time.sleep(10)"], **kw),
    )
    times = iter([0, 31])
    monkeypatch.setattr(sandbox.time, "monotonic", lambda: next(times))
    with pytest.raises(TimeoutError):
        sandbox._run(SandboxCommand(tmp_path, ("/provider",)), b"")


def test_two_commands_join_through_authorized_ledger(tmp_path, monkeypatch):
    attempt = Attempt("a", 1, 0)
    ledger = AttemptLedger(tmp_path / "ledger.db", (attempt,), budget=Budget(1, 0))
    provider = SandboxCommand(tmp_path, ("/provider",))
    evaluator = SandboxCommand(tmp_path, ("/evaluator",))
    calls = []

    def launch(command, payload):
        calls.append((command, payload))
        if command == provider:
            return b"artifact"
        assert command == evaluator
        return b'{"verified_success":true,"critical_violation":false}'

    monkeypatch.setattr(sandbox, "_run", launch)
    with pytest.raises(ValueError, match="separate commands"):
        run_next_sandboxed(ledger, authorized=True, provider=provider, evaluator=provider, workspace=tmp_path)
    with pytest.raises(ValueError, match="authorization"):
        run_next_sandboxed(ledger, authorized=False, provider=provider, evaluator=evaluator, workspace=tmp_path)
    assert calls == []
    result = run_next_sandboxed(
        ledger, authorized=True, provider=provider, evaluator=evaluator, workspace=tmp_path,
    )
    provider_command, provider_payload = calls[0]
    evaluator_command, evaluator_payload = calls[1]
    assert provider_command == provider and evaluator_command == evaluator
    metadata_size = int.from_bytes(evaluator_payload[:4], "big")
    assert evaluator_payload[4:4 + metadata_size] == provider_payload
    assert json.loads(provider_payload) == {"run_id": "a", "number": 1, "max_cost_micros": 0}
    assert evaluator_payload[4 + metadata_size:] == b"artifact"
    assert ledger.assessments() == ((result.receipt, Assessment("evaluated", Evaluation(True, False))),)


def test_launcher_failure_reserves_without_fallback(tmp_path, monkeypatch):
    attempt = Attempt("a", 1, 0)
    ledger = AttemptLedger(tmp_path / "ledger.db", (attempt,), budget=Budget(1, 0))
    provider = SandboxCommand(tmp_path, ("/provider",))
    evaluator = SandboxCommand(tmp_path, ("/evaluator",))
    calls = []

    def unavailable(argv, **options):
        calls.append(argv[0])
        raise FileNotFoundError("launcher unavailable")

    monkeypatch.setattr(sandbox.subprocess, "Popen", unavailable)
    with pytest.raises(FileNotFoundError, match="launcher unavailable"):
        run_next_sandboxed(
            ledger, authorized=True, provider=provider, evaluator=evaluator, workspace=tmp_path,
        )
    assert calls == ["/usr/bin/bwrap"]
    assert ledger.pending_attempt() == attempt
    assert ledger.receipts() == ()


@pytest.mark.skipif(os.environ.get("AUDITOR_RUN_NAMESPACE_SMOKE") != "1",
                    reason="requires Bubblewrap, a static C compiler, and user namespaces")
def test_real_namespace_smoke(tmp_path, monkeypatch):
    # The smoke probe only handles synthetic input. Keep its launcher
    # diagnostics visible while production continues to discard stderr.
    popen = subprocess.Popen

    def launch(argv, **options):
        return popen(argv, **(options | {"stderr": None}))

    monkeypatch.setattr(sandbox.subprocess, "Popen", launch)
    rootfs = tmp_path / "root"
    rootfs.mkdir()
    for name in ("dev", "proc", "tmp", "work"):
        (rootfs / name).mkdir()
    sentinel = tmp_path / "host-only"
    sentinel.write_text("host fixture")
    source = tmp_path / "probe.c"
    source.write_text(r"""
#include <dirent.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char network[128];
    DIR *work = opendir("/work");
    struct dirent *entry;
    ssize_t size = readlink("/proc/self/ns/net", network, sizeof(network) - 1);
    if (!work || argc != 3 || size < 0) return 1;
    network[size] = '\0';
    if (!strcmp(network, argv[1]) || access(argv[2], F_OK) == 0) return 2;
    while ((entry = readdir(work))) {
        if (strcmp(entry->d_name, ".") && strcmp(entry->d_name, "..")) return 3;
    }
    closedir(work);
    FILE *scratch = fopen("/work/probe", "w");
    if (!scratch) return 4;
    fclose(scratch);
    FILE *root = fopen("/unexpected-write", "w");
    if (root) return 5;
    puts("isolated");
    return 0;
}
""")
    subprocess.run(["cc", "-static", str(source), "-o", str(rootfs / "probe")], check=True)
    command = SandboxCommand(rootfs, ("/probe", os.readlink("/proc/self/ns/net"), str(sentinel)))
    assert sandbox._run(command, b"") == sandbox._run(command, b"") == b"isolated\n"
