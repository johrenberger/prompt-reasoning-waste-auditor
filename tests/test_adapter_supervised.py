"""Offline supervisor integration for the three host launch contracts."""

import json
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from adapters.contracts import ModelPin, Tokens
from adapters import supervised
from adapters.supervised import HostCapture, HostInvocation, HostPlan, run_next_host
from harness.ledger import AttemptLedger
from harness.plan import Attempt, Budget


PIN = ModelPin("provider/model", "1" * 64)
EXECUTABLE = Path("/approved/bin/host")
PROMPT = "fixture prompt"
EXECUTABLE_DIGEST = "2" * 64
TRANSCRIPTS = {
    "codex": ('{"type":"thread.started"}\n{"type":"turn.started"}\n'
              '{"type":"turn.completed","usage":{"input_tokens":10,"output_tokens":5}}\n'),
    "claude_code": json.dumps({
        "type": "result", "subtype": "success", "is_error": False,
        "modelUsage": {"provider/model": {"inputTokens": 7, "cacheReadInputTokens": 2,
                                         "cacheCreationInputTokens": 1, "outputTokens": 5}},
    }),
    "openclaw": json.dumps({
        "ok": True, "status": "ok", "provider": "provider", "model": "model",
        "usage": {"input": 7, "cacheRead": 2, "cacheWrite": 1, "output": 5},
    }),
}


def captured(cost, status, effective, fresh, stdout, *, digest=EXECUTABLE_DIGEST):
    return HostCapture(cost, status, effective, fresh, digest, stdout)


def invocation(**changes):
    defaults = dict(run_id="fixture", host="codex", executable=EXECUTABLE,
                    executable_sha256=EXECUTABLE_DIGEST, expected=PIN, prompt=PROMPT)
    return HostInvocation(**(defaults | changes))


def plan(tmp_path, supervisor, *, host="codex", authorized=True):
    attempts = (Attempt("fixture", 1, 5),)
    manifest = HostPlan((invocation(host=host),))
    ledger = AttemptLedger(tmp_path / "ledger.db", attempts, budget=Budget(1, 5),
                           manifest_sha256=manifest.sha256)
    return ledger, lambda: run_next_host(ledger, authorized=authorized, plan=manifest, supervisor=supervisor)


@pytest.mark.parametrize("host,flags", [
    ("codex", ("-a", "never", "exec", "--sandbox", "read-only", "--json", "--ephemeral")),
    ("claude_code", ("--restricted", "-p", "--output-format", "json", "--no-session-persistence")),
    ("openclaw", ("agent", "exec", "--json", "--message-file", "-")),
])
def test_supervised_host_contract(tmp_path, host, flags):
    calls = []

    def supervisor(request):
        calls.append(request)
        assert request.host == host
        assert request.attempt == Attempt("fixture", 1, 5)
        assert request.expected == PIN
        assert request.executable_sha256 == EXECUTABLE_DIGEST
        assert request.argv == (str(EXECUTABLE), *flags, "--model", PIN.model_id) + (
            ("-",) if host == "codex" else ()
        )
        assert request.stdin == PROMPT.encode()
        assert PROMPT not in repr(request)
        output = captured(4, 0, PIN, True, TRANSCRIPTS[host])
        assert TRANSCRIPTS[host] not in repr(output)
        return output

    ledger, run = plan(tmp_path, supervisor, host=host)
    result = run()
    assert result.usage == (Tokens(10, None, 5, None) if host == "codex" else Tokens(10, 2, 5, None, 1))
    assert ledger.receipts() == (result.receipt,)
    assert ledger.assessments() == ()
    assert run() is None
    assert len(calls) == 1


@pytest.mark.parametrize("changes,message", [
    ({"run_id": ""}, "requires a run ID"),
    ({"run_id": None}, "requires a run ID"),
    ({"executable_sha256": "x"}, "invalid executable"),
    ({"executable_sha256": None}, "invalid executable"),
    ({"host": "other"}, "unsupported host"),
    ({"executable": Path("relative")}, "must be absolute"),
    ({"expected": None}, "valid supervisor model pin"),
    ({"expected": ModelPin("--model", "1" * 64)}, "valid supervisor model pin"),
    ({"expected": ModelPin("model\0", "1" * 64)}, "valid supervisor model pin"),
    ({"prompt": None}, "nonempty text"),
    ({"prompt": " "}, "nonempty text"),
    ({"prompt": "é" * 2_097_153}, "byte limit"),
])
def test_invalid_invocation(changes, message):
    with pytest.raises(ValueError, match=message):
        invocation(**changes)


def test_authorization_fails_before_reservation(tmp_path):
    ledger, run = plan(tmp_path, unexpected, authorized=1)
    with pytest.raises(ValueError, match="explicit host execution authorization"):
        run()
    assert ledger.pending_attempt() is None


def unexpected(*_):
    pytest.fail("unexpected host dispatch")


@pytest.mark.parametrize("capture", [captured(5, 2, PIN, True, "ignored"), captured(6, 0, PIN, True, "ignored")])
def test_failed_or_over_ceiling_run_retains_cost(tmp_path, capture):
    ledger, run = plan(tmp_path, lambda _: capture)
    result = run()
    assert result.usage is None
    assert result.receipt.cost_micros == capture.cost_micros
    assert ledger.receipts() == (result.receipt,)


@pytest.mark.parametrize("capture,message", [
    (captured(1, True, PIN, True, ""), "invalid host exit code"),
    (captured(1, 0, PIN, False, ""), "fresh host session"),
    (captured(1, 0, PIN, True, "", digest="f" * 64), "effective executable differs"),
    (captured(1, 0, ModelPin("other", "1" * 64), True, ""), "differs from the frozen pin"),
    (captured(1, 0, PIN, True, None), "stream limit"),
    (captured(1, 0, PIN, True, " " * 8_388_609), "stream limit"),
    (captured(1, 0, PIN, True, "invalid"), "invalid Codex JSONL"),
])
def test_invalid_telemetry_retains_cost(tmp_path, capture, message):
    ledger, run = plan(tmp_path, lambda _: capture)
    with pytest.raises(ValueError, match=message):
        run()
    assert [receipt.cost_micros for receipt in ledger.receipts()] == [1]


def test_missing_receipt_leaves_attempt_unresolved(tmp_path):
    def interrupted(_):
        raise OSError("fixture credential")

    ledger, run = plan(tmp_path, interrupted)
    with pytest.raises(RuntimeError, match="did not report a terminal receipt") as caught:
        run()
    assert "fixture credential" not in str(caught.value)
    assert ledger.pending_attempt() == Attempt("fixture", 1, 5)
    with pytest.raises(ValueError, match="reconcile"):
        run()


def test_invalid_capture_keeps_reservation(tmp_path):
    ledger, run = plan(tmp_path, lambda _: None)
    with pytest.raises(ValueError, match="invalid terminal host receipt"):
        run()
    assert ledger.pending_attempt() == Attempt("fixture", 1, 5)


@pytest.mark.parametrize("entries,message", [
    ([], "nonempty immutable"),
    ((), "nonempty immutable"),
    ((None,), "invalid host invocation"),
    ((invocation(), invocation()), "duplicate run ID"),
])
def test_invalid_manifest(entries, message):
    with pytest.raises(ValueError, match=message):
        HostPlan(entries)


def test_manifest_rejects_drift_before_reservation_and_after_restart(tmp_path):
    original = invocation()
    frozen = HostPlan((original,))
    attempts = (Attempt(original.run_id, 1, 5),)
    budget = Budget(1, 5)
    path = tmp_path / "ledger.db"
    AttemptLedger(path, attempts, budget=budget, manifest_sha256=frozen.sha256)
    ledger = AttemptLedger(path, attempts, budget=budget, manifest_sha256=frozen.sha256)
    for fields in (
        {"prompt": "different prompt"},
        {"host": "openclaw"},
        {"executable": Path("/different/host")},
        {"expected": ModelPin("other-model", PIN.config_sha256)},
        {"expected": ModelPin(PIN.model_id, "f" * 64)},
        {"executable_sha256": "4" * 64},
    ):
        changed = HostPlan((replace(original, **fields),))
        with pytest.raises(ValueError, match="frozen execution manifest"):
            run_next_host(ledger, authorized=True, plan=changed, supervisor=unexpected)
        with pytest.raises(ValueError, match="different plan or budget"):
            AttemptLedger(path, attempts, budget=budget, manifest_sha256=changed.sha256)
    with pytest.raises(ValueError, match="cover exactly"):
        run_next_host(ledger, authorized=True, plan=HostPlan((invocation(run_id="other"),)),
                      supervisor=unexpected)
    assert ledger.pending_attempt() is None
    assert PROMPT.encode() not in path.read_bytes()


def test_manifest_stable_order_and_mixed_hosts(tmp_path):
    first = invocation()
    second = invocation(run_id="another", host="openclaw")
    frozen = HostPlan((second, first))
    assert frozen.sha256 == HostPlan((first, second)).sha256
    ledger = AttemptLedger(tmp_path / "ledger.db", (Attempt(first.run_id, 1, 0), Attempt(second.run_id, 1, 0)),
                           budget=Budget(2, 0), manifest_sha256=frozen.sha256)
    called = []

    def supervisor(request):
        called.append((request.attempt.run_id, request.host))
        return captured(0, 0, PIN, True, TRANSCRIPTS[request.host])

    for entry in (first, second):
        result = run_next_host(ledger, authorized=True, plan=frozen, supervisor=supervisor)
        assert result.receipt.attempt.run_id == entry.run_id
    assert called == [(first.run_id, first.host), (second.run_id, second.host)]


def test_ledger_rejects_invalid_binding_and_unbound_reservation(tmp_path):
    attempts, budget = (Attempt("fixture", 1, 0),), Budget(1, 0)
    path = tmp_path / "ledger.db"
    for digest in (True, "abc"):
        with pytest.raises(ValueError, match="invalid execution manifest digest"):
            AttemptLedger(path, attempts, budget=budget, manifest_sha256=digest)
    manifest = HostPlan((invocation(),))
    ledger = AttemptLedger(path, attempts, budget=budget, manifest_sha256=manifest.sha256)
    with pytest.raises(ValueError, match="frozen execution manifest"):
        ledger.reserve_next()
    assert ledger.pending_attempt() is None


def test_rejects_unvalidated_manifest_claims(tmp_path):
    ledger, _ = plan(tmp_path, unexpected)
    formal = HostPlan((invocation(),))
    claim = SimpleNamespace(sha256=formal.sha256, invocations=(invocation(prompt="changed"),))
    with pytest.raises(ValueError, match="validated host manifest"):
        run_next_host(ledger, authorized=True, plan=claim, supervisor=unexpected)
    assert ledger.pending_attempt() is None


def test_approved_argv_does_not_change_with_command_defaults(monkeypatch):
    entry = invocation()
    manifest = HostPlan((entry,))
    initial = entry.argv
    monkeypatch.setitem(supervised._COMMANDS, "codex", ("different",))
    assert entry.argv == initial
    assert HostPlan((entry,)).sha256 == manifest.sha256
    assert HostPlan((invocation(),)).sha256 != manifest.sha256
