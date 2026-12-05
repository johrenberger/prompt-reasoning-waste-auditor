"""Concrete networkless supervisor and executable fixture smoke tests."""

import hashlib
import json
import os
import subprocess
from dataclasses import replace
from pathlib import Path

import pytest

from adapters.contracts import ModelPin
from adapters.offline_supervisor import OfflineSupervisor
from adapters.supervised import HostInvocation, HostPlan, HostRequest, run_next_host
from harness.ledger import AttemptLedger
from harness.plan import Attempt, Budget
from harness.sandbox import SandboxCommandFailed


PIN = ModelPin("fixture/model", "1" * 64)


def request_for(tmp_path):
    (tmp_path / "fixture").write_bytes(b"executable fixture")
    digest = hashlib.sha256(b"executable fixture").hexdigest()
    return HostRequest("codex", Attempt("test", 1, 0), PIN, ("/fixture",), digest, b"prompt")


@pytest.mark.parametrize("cause, status, stdout", [
    (b"result", 0, "result"), (b"\xff", 0, None), (SandboxCommandFailed(4), 4, None),
])
def test_transport_records_zero_cost(tmp_path, monkeypatch, cause, status, stdout):
    request = request_for(tmp_path)

    def run(_command, payload):
        assert payload == b"prompt"
        if isinstance(cause, Exception):
            raise cause
        return cause

    monkeypatch.setattr("harness.sandbox._run", run)
    capture = OfflineSupervisor(tmp_path, PIN)(request)
    assert (capture.cost_micros, capture.exit_code, capture.stdout) == (0, status, stdout)
    assert capture.effective == PIN
    assert capture.executable_sha256 == request.executable_sha256


def test_rejects_paid_attempt_mismatched_pin_and_digest(tmp_path, monkeypatch):
    request = request_for(tmp_path)
    supervisor = OfflineSupervisor(tmp_path, PIN)
    monkeypatch.setattr("harness.sandbox._run", lambda *_: pytest.fail("unexpected dispatch"))
    with pytest.raises(ValueError, match="zero-cost"):
        supervisor(replace(request, attempt=Attempt("test", 1, 1)))
    with pytest.raises(ValueError, match="differs from the frozen pin"):
        supervisor(replace(request, expected=ModelPin("different", "1" * 64)))
    with pytest.raises(ValueError, match="digest differs"):
        supervisor(replace(request, executable_sha256="f" * 64))


def test_rejects_executable_outside_root_or_directory(tmp_path):
    root = tmp_path / "sealed"
    root.mkdir()
    request = request_for(tmp_path)
    (root / "fixture").symlink_to(tmp_path / "fixture")
    supervisor = OfflineSupervisor(root, PIN)
    with pytest.raises(ValueError, match="inside the sealed root"):
        supervisor(request)
    (root / "fixture").unlink()
    (root / "fixture").mkdir()
    with pytest.raises(ValueError, match="inside the sealed root"):
        supervisor(request)


def test_rejects_in_root_links_and_paths_shadowed_by_sandbox_mounts(tmp_path):
    request = request_for(tmp_path)
    supervisor = OfflineSupervisor(tmp_path, PIN)
    (tmp_path / "link").symlink_to(tmp_path / "fixture")
    with pytest.raises(ValueError, match="inside the sealed root"):
        supervisor(replace(request, argv=("/link",)))
    for path in ("/dev/fixture", "/proc/fixture", "/tmp/fixture", "/work/fixture", "/parent/../fixture"):
        with pytest.raises(ValueError, match="crosses a sandbox mount"):
            supervisor(replace(request, argv=(path,)))


@pytest.mark.skipif(os.environ.get("AUDITOR_RUN_NAMESPACE_SMOKE") != "1",
                    reason="requires Bubblewrap, a static C compiler, and user namespaces")
def test_real_namespace_smoke_for_all_host_adapters(tmp_path):
    root = tmp_path / "root"
    root.mkdir()
    for name in ("dev", "proc", "tmp", "work"):
        (root / name).mkdir()

    transcripts = {
        "codex": ('{"type":"thread.started"}\n{"type":"turn.started"}\n'
                  '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}\n'),
        "claude_code": json.dumps({
            "type": "result", "subtype": "success", "is_error": False,
            "modelUsage": {"fixture/model": {"inputTokens": 7, "cacheReadInputTokens": 2,
                                             "cacheCreationInputTokens": 1, "outputTokens": 5}},
        }),
        "openclaw": json.dumps({
            "ok": True, "status": "ok", "provider": "fixture", "model": "model",
            "usage": {"input": 7, "cacheRead": 2, "cacheWrite": 1, "output": 5},
        }),
    }
    invocations = []
    for host, transcript in transcripts.items():
        executable = root / host
        source = tmp_path / f"{host}.c"
        source.write_text(
            '#include <stdio.h>\n#include <string.h>\n'
            'int main(void) { char prompt[80]; '
            'if (!fgets(prompt, sizeof(prompt), stdin) || strcmp(prompt, "fixture prompt")) return 2; '
            f'fputs({json.dumps(transcript)}, stdout); return 0; }}\n'
        )
        subprocess.run(["cc", "-static", str(source), "-o", str(executable)], check=True)
        pin = hashlib.sha256(executable.read_bytes()).hexdigest()
        invocations.append(HostInvocation(host, host, Path(f"/{host}"), pin, PIN, "fixture prompt"))

    manifest = HostPlan(tuple(invocations))
    attempts = tuple(Attempt(host, 1, 0) for host in transcripts)
    database = tmp_path / "ledger.db"
    ledger = AttemptLedger(database, attempts, budget=Budget(3, 0), manifest_sha256=manifest.sha256)
    supervisor = OfflineSupervisor(root, PIN)
    for host in transcripts:
        result = run_next_host(ledger, authorized=True, plan=manifest, supervisor=supervisor)
        assert result.receipt.attempt.run_id == host
        assert result.usage.total == 15
    assert run_next_host(ledger, authorized=True, plan=manifest, supervisor=supervisor) is None
    assert [receipt.cost_micros for receipt in ledger.receipts()] == [0, 0, 0]
    assert b"fixture prompt" not in database.read_bytes()
