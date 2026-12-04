"""Offline provider and independent evaluator integration fixtures."""

import pytest

from harness.ledger import Assessment, AttemptLedger
from harness.offline import Evaluation, ProviderResult, run_next_offline
from harness.plan import Attempt, Budget


def run(tmp_path, provider, evaluator, *, authorized=True, cap=0, count=1):
    attempts = tuple(Attempt("a", number, cap) for number in range(1, count + 1))
    ledger = AttemptLedger(tmp_path / "experiment.db", attempts, budget=Budget(count, cap * count))
    return ledger, lambda: run_next_offline(
        ledger, authorized=authorized, provider=provider, evaluator=evaluator, workspace=tmp_path,
    )


def unexpected(*args):
    pytest.fail("unexpected callback")


def test_provider_and_evaluator_get_separate_fresh_directories(tmp_path):
    provider_paths = []

    def provide(attempt, directory):
        assert list(directory.iterdir()) == []
        provider_paths.append(directory)
        (directory / "local-only").write_text("fixture")
        return ProviderResult(0, b"result")

    def evaluate(attempt, artifact, directory):
        assert not provider_paths[-1].exists()
        assert list(directory.iterdir()) == []
        assert artifact == b"result"
        return Evaluation(True, False)

    ledger, execute = run(tmp_path, provide, evaluate, count=2)
    assert execute().evaluation == Evaluation(True, False)
    assert execute().evaluation == Evaluation(True, False)
    assert execute() is None
    assert [receipt.cost_micros for receipt in ledger.receipts()] == [0, 0]
    assert len(set(provider_paths)) == 2
    reopened = AttemptLedger(
        tmp_path / "experiment.db", (Attempt("a", 1, 0), Attempt("a", 2, 0)),
        budget=Budget(2, 0),
    )
    assert reopened.assessments() == tuple(
        (receipt, Assessment("evaluated", Evaluation(True, False))) for receipt in ledger.receipts()
    )


def test_gates_run_before_reserving_or_dispatching(tmp_path):
    for index, (authorized, cap, evaluator, match) in enumerate([
        (False, 0, lambda *_: None, "authorization required"),
        (True, 1, lambda *_: None, "zero-cost plan"),
        (True, 0, unexpected, "separate fixtures"),
    ]):
        directory = tmp_path / str(index)
        directory.mkdir()
        ledger, execute = run(directory, unexpected, evaluator, authorized=authorized, cap=cap)
        with pytest.raises(ValueError, match=match):
            execute()
        assert ledger.pending_attempt() is None


def test_unknown_provider_cost_requires_reconciliation(tmp_path):
    def interrupted(*args):
        raise OSError("provider interrupted")

    ledger, execute = run(tmp_path, interrupted, unexpected)
    with pytest.raises(OSError, match="interrupted"):
        execute()
    assert ledger.pending_attempt() == Attempt("a", 1, 0)
    with pytest.raises(ValueError, match="reconcile"):
        execute()


def test_workspace_setup_failure_does_not_reserve(tmp_path):
    attempt = Attempt("a", 1, 0)
    ledger = AttemptLedger(tmp_path / "experiment.db", (attempt,), budget=Budget(1, 0))
    with pytest.raises(FileNotFoundError):
        run_next_offline(
            ledger, authorized=True, provider=unexpected, evaluator=lambda *_: None,
            workspace=tmp_path / "missing",
        )
    assert ledger.pending_attempt() is None


@pytest.mark.parametrize("result", [ProviderResult(0, None), ProviderResult(1, b"breach")])
def test_provider_failure_and_cost_breach_are_recorded(tmp_path, result):
    ledger, execute = run(tmp_path, lambda *_: result, unexpected)
    completion = execute()
    assert completion.evaluation is None
    assert ledger.receipts() == (completion.receipt,)
    assert completion.receipt.cost_micros == result.cost_micros
    status = "over_ceiling" if completion.receipt.over_ceiling else "provider_failed"
    assert ledger.assessments() == ((completion.receipt, Assessment(status)),)


@pytest.mark.parametrize("artifact,evaluator,message", [
    ("text", unexpected, "artifact must be bytes"),
    (b"result", lambda *_: True, "invalid evaluator result"),
    (b"result", lambda *_: Evaluation(True, None), "flags must be boolean"),
    (b"result", lambda *_: Evaluation(1, False), "flags must be boolean"),
])
def test_failed_evaluation_preserves_actual_cost(tmp_path, artifact, evaluator, message):
    ledger, execute = run(tmp_path, lambda *_: ProviderResult(0, artifact), evaluator)
    with pytest.raises(ValueError, match=message):
        execute()
    assert ledger.pending_attempt() is None
    assert [receipt.cost_micros for receipt in ledger.receipts()] == [0]
    assert ledger.assessments() == ((ledger.receipts()[0], Assessment("evaluation_failed")),)



def test_interruption_during_evaluation_leaves_assessment_unresolved(tmp_path):
    def interrupted(*args):
        raise KeyboardInterrupt

    ledger, execute = run(tmp_path, lambda *_: ProviderResult(0, b"result"), interrupted)
    with pytest.raises(KeyboardInterrupt):
        execute()
    assert len(ledger.receipts()) == 1
    assert ledger.assessments() == ()
    assert execute() is None
