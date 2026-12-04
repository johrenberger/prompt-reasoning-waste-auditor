"""Sandbox launch contract and offline integration tests."""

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
    assert set(("--unshare-all", "--disable-userns", "--die-with-parent", "--clearenv")) <= set(argv)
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
    assert calls == [
        (provider, b'{"run_id": "a", "number": 1, "max_cost_micros": 0}'),
        (evaluator, b"artifact"),
    ]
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
