"""Offline supervisor integration for the three host launch contracts."""

import json
from pathlib import Path

import pytest

from adapters.contracts import ModelPin, Tokens
from adapters.supervised import HostCapture, run_next_host
from harness.ledger import AttemptLedger
from harness.plan import Attempt, Budget


PIN = ModelPin("provider/model", "1" * 64)
EXECUTABLE = Path("/approved/bin/host")
PROMPT = "fixture prompt"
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


def plan(tmp_path, supervisor, **changes):
    attempts = (Attempt("fixture", 1, 5),)
    ledger = AttemptLedger(tmp_path / "ledger.db", attempts, budget=Budget(1, 5))
    options = dict(authorized=True, host="codex", executable=EXECUTABLE, expected=PIN,
                   prompt=PROMPT, supervisor=supervisor)
    return ledger, lambda: run_next_host(ledger, **(options | changes))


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
        assert request.argv == (str(EXECUTABLE), *flags, "--model", PIN.model_id) + (
            ("-",) if host == "codex" else ()
        )
        assert request.stdin == PROMPT.encode()
        assert PROMPT not in repr(request)
        output = HostCapture(4, 0, PIN, True, TRANSCRIPTS[host])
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
    ({"authorized": 1}, "explicit host execution authorization"),
    ({"host": "other"}, "unsupported host"),
    ({"executable": Path("relative")}, "must be absolute"),
    ({"expected": None}, "valid supervisor model pin"),
    ({"expected": ModelPin("--model", "1" * 64)}, "valid supervisor model pin"),
    ({"expected": ModelPin("model\0", "1" * 64)}, "valid supervisor model pin"),
    ({"prompt": None}, "nonempty text"),
    ({"prompt": " "}, "nonempty text"),
    ({"prompt": "é" * 2_097_153}, "byte limit"),
])
def test_preflight_fails_before_reservation(tmp_path, changes, message):
    def unexpected(*_):
        pytest.fail("host launch was not authorized")

    ledger, run = plan(tmp_path, unexpected, **changes)
    with pytest.raises(ValueError, match=message):
        run()
    assert ledger.pending_attempt() is None


@pytest.mark.parametrize("capture", [HostCapture(5, 2, PIN, True, "ignored"), HostCapture(6, 0, PIN, True, "ignored")])
def test_failed_or_over_ceiling_run_retains_cost(tmp_path, capture):
    ledger, run = plan(tmp_path, lambda _: capture)
    result = run()
    assert result.usage is None
    assert result.receipt.cost_micros == capture.cost_micros
    assert ledger.receipts() == (result.receipt,)


@pytest.mark.parametrize("capture,message", [
    (HostCapture(1, True, PIN, True, ""), "invalid host exit code"),
    (HostCapture(1, 0, PIN, False, ""), "fresh host session"),
    (HostCapture(1, 0, ModelPin("other", "1" * 64), True, ""), "differs from the frozen pin"),
    (HostCapture(1, 0, PIN, True, None), "stream limit"),
    (HostCapture(1, 0, PIN, True, " " * 8_388_609), "stream limit"),
    (HostCapture(1, 0, PIN, True, "invalid"), "invalid Codex JSONL"),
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
