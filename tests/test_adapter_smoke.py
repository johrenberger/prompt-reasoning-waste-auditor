"""Operator authorization tests for a batch of three host smoke attempts."""

from dataclasses import replace

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from adapters.smoke import SmokeBatch, run_next_smoke
from adapters.supervised import HostCapture, HostPlan
from test_adapter_supervised import PIN, TRANSCRIPTS, invocation


@pytest.fixture
def batch(tmp_path):
    plan = HostPlan(tuple(invocation(run_id=host, host=host) for host in TRANSCRIPTS))
    return SmokeBatch(plan, tmp_path / "smoke.db", "7" * 64, 5, 15)


def signed(batch):
    signer = Ed25519PrivateKey.generate()
    return dict(trusted_key=signer.public_key().public_bytes_raw(),
                signature=signer.sign(batch.approval_payload()))


def unexpected(*_):
    pytest.fail("unexpected host dispatch")


def run(batch, supervisor=unexpected, **changes):
    options = dict(configured_supervisor_sha256=batch.supervisor_sha256, **signed(batch))
    return run_next_smoke(batch, supervisor=supervisor, **(options | changes))


def test_approved_batch_runs_at_most_once_per_host_across_reopens(batch):
    requests = []
    credentials = signed(batch)

    def supervisor(request):
        requests.append(request)
        return HostCapture(5, 0, PIN, True, request.executable_sha256, TRANSCRIPTS[request.host])

    results = [run(batch, supervisor, **credentials) for _ in range(3)]
    assert run(batch, supervisor, **credentials) is None
    assert [request.host for request in requests] == ["claude_code", "codex", "openclaw"]
    assert all(request.attempt.number == 1 and request.attempt.max_cost_micros == 5 for request in requests)
    assert sum(result.receipt.cost_micros for result in results) == 15
    assert all(result.usage.total == 15 for result in results)


def test_missing_or_mismatched_authority_never_opens_ledger(batch):
    with pytest.raises(ValueError, match="validated smoke batch"):
        run_next_smoke(None, trusted_key=b"", signature=b"",
                       configured_supervisor_sha256=batch.supervisor_sha256, supervisor=unexpected)
    with pytest.raises(InvalidSignature):
        run(batch, signature=b"")
    with pytest.raises(ValueError, match="configured supervisor differs"):
        run(batch, configured_supervisor_sha256="8" * 64)
    for change in (
        {"total_micros": 16}, {"per_attempt_micros": 4},
        {"ledger_path": batch.ledger_path.with_name("other.db")}, {"supervisor_sha256": "8" * 64},
        {"plan": HostPlan(tuple(replace(entry, prompt="changed") for entry in batch.plan.invocations))},
    ):
        modified = replace(batch, **change)
        with pytest.raises(InvalidSignature):
            run(modified, **signed(batch))
        assert not modified.ledger_path.exists()
    assert not batch.ledger_path.exists()


def test_invalid_plan_identity_paths_and_limits(batch, tmp_path):
    entries = batch.plan.invocations
    for changes, message in (
        ({"plan": None}, "exactly one run"),
        ({"plan": HostPlan(entries[:2])}, "exactly one run"),
        ({"plan": HostPlan(entries[:2] + (replace(entries[0], run_id="duplicate-host"),))}, "exactly one run"),
        ({"ledger_path": batch.ledger_path.relative_to(tmp_path)}, "absolute and canonical"),
        ({"ledger_path": tmp_path / "sub" / ".." / "smoke.db"}, "absolute and canonical"),
        ({"supervisor_sha256": None}, "invalid smoke supervisor digest"),
        ({"supervisor_sha256": "xyz"}, "invalid smoke supervisor digest"),
        ({"total_micros": 14}, "planned cost exceeds budget"),
        ({"per_attempt_micros": True}, "attempt cost ceiling"),
    ):
        with pytest.raises(ValueError, match=message):
            replace(batch, **changes)


def test_pending_charge_blocks_remaining_smokes(batch):
    def unavailable(_):
        raise OSError("fixture supervisor interrupted")

    credentials = signed(batch)
    with pytest.raises(RuntimeError, match="terminal receipt"):
        run(batch, unavailable, **credentials)
    with pytest.raises(ValueError, match="reconcile"):
        run(batch, **credentials)
