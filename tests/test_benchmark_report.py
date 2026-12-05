"""Reference reports built from complete paired synthetic evidence."""

import hashlib
import json
from dataclasses import replace

import pytest
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from scripts.benchmark_report import Measurement, Reconciliations, report_approval_payload, report_json
from test_benchmark import FROZEN


def measurements(benchmark=FROZEN, *, all_fail=False):
    evidence = {}
    for phase, plan in benchmark.plans().items():
        evidence[phase] = []
        for run in plan:
            hybrid = run["variant"] == "hybrid"
            task = int(run["task"].split("-")[-1])
            evidence[phase].append(Measurement(
                run["run_id"], not all_fail and task < (19 if hybrid else 5), False,
                1 if hybrid else 9, 0 if hybrid else 1, 120, 2,
                20, 10, 3, 2, 0,
            ))
    return evidence["discovery"], evidence["confirmation"]


VERIFIED = Reconciliations("1" * 64, "2" * 64)


def attest(discovery, confirmation, *, reconciliations=None):
    unsigned = json.loads(report_json(FROZEN, discovery, confirmation, synthetic=True))
    signer = Ed25519PrivateKey.generate()
    payload = report_approval_payload(unsigned["benchmark_sha256"], unsigned["measurement_sha256"],
                                      reconciliations=reconciliations)
    return dict(trusted_key=signer.public_key().public_bytes_raw(), signature=signer.sign(payload))


def observed_report(discovery, confirmation):
    return report_json(FROZEN, discovery, confirmation, synthetic=False, reconciliations=VERIFIED,
                       **attest(discovery, confirmation, reconciliations=VERIFIED))


def test_report_is_reproducible_and_tracks_all_run_costs():
    discovery, confirmation = measurements()
    result = report_json(FROZEN, discovery, confirmation, synthetic=True)
    assert result == report_json(FROZEN, reversed(discovery), reversed(confirmation), synthetic=True)
    report = json.loads(result)
    assert report["benchmark_sha256"] == FROZEN.sha256
    assert report["synthetic"] is True and report["validated_savings_fraction"] is None
    assert report["review_attestation"] is None
    arm = report["discovery"]["by_model"]["monolithic"]["model-a"]
    assert arm == {
        "runs": 60, "verified_successes": 15, "critical_violations": 0,
        "model_cost_micros": 540, "tool_cost_micros": 60, "cost_per_verified_success_micros": 40,
        "elapsed_ms": 7200, "tool_calls": 120,
        "tokens": {"input_tokens": 1200, "output_tokens": 600, "cached_input_tokens": 180,
                   "reasoning_tokens": 120, "cache_write_tokens": 0},
    }


def test_claim_requires_both_phases_and_observed_evidence():
    discovery, confirmation = measurements()
    approved = json.loads(observed_report(discovery, confirmation))
    assert approved["validated_savings_fraction"] == pytest.approx(1 - (120 / 114) / (1200 / 30))
    for index in (0, 1):
        changed = [list(discovery), list(confirmation)]
        changed[index][0] = replace(changed[index][0], critical_violation=True)
        blocked = json.loads(observed_report(*changed))
        assert blocked["validated_savings_fraction"] is None
    assert json.loads(report_json(FROZEN, discovery, confirmation, synthetic=True))["validated_savings_fraction"] is None


def test_missing_tokens_and_no_success_remain_undefined():
    discovery, confirmation = measurements(all_fail=True)
    discovery[0] = replace(discovery[0], input_tokens=None)
    report = json.loads(observed_report(discovery, confirmation))
    first = FROZEN.plans()["discovery"][0]
    arm = report["discovery"]["by_model"][first["variant"]][first["model"]]
    assert arm["tokens"]["input_tokens"] is None
    assert arm["cost_per_verified_success_micros"] is None
    assert report["validated_savings_fraction"] is None


def test_incomplete_misattributed_or_over_ceiling_evidence_is_rejected():
    discovery, confirmation = measurements()
    with pytest.raises(ValueError, match="incomplete"):
        report_json(FROZEN, discovery[:-1], confirmation, synthetic=True)
    for invalid in (None, discovery[0], confirmation[0]):
        with pytest.raises(ValueError, match="unexpected, duplicate, or invalid"):
            report_json(FROZEN, discovery + [invalid], confirmation, synthetic=True)
    confirmation[0] = replace(confirmation[0], model_cost_micros=11)
    with pytest.raises(ValueError, match="exceeds frozen run cost cap"):
        report_json(FROZEN, discovery, confirmation, synthetic=True)
    with pytest.raises(ValueError, match="kind must be explicit"):
        report_json(FROZEN, discovery, confirmation, synthetic=None)


@pytest.mark.parametrize("changes,message", [
    ({"run_id": ""}, "run ID"),
    ({"run_id": None}, "run ID"),
    ({"verified_success": 1}, "evaluation flags"),
    ({"critical_violation": None}, "evaluation flags"),
    ({"model_cost_micros": True}, "nonnegative integer"),
    ({"tool_cost_micros": -1}, "nonnegative integer"),
    ({"model_cost_micros": 2**53 + 1}, "exact integer range"),
    ({"input_tokens": False}, "nonnegative integer or unavailable"),
    ({"output_tokens": -1}, "nonnegative integer or unavailable"),
    ({"cached_input_tokens": 11}, "exceeds its inclusive total"),
])
def test_invalid_run_telemetry(changes, message):
    row = Measurement("fixture", True, False, 1, 0, 100, 0, input_tokens=10)
    with pytest.raises(ValueError, match=message):
        replace(row, **changes)


def test_observed_report_requires_attestation_bound_to_the_measurements():
    discovery, confirmation = measurements()
    approval = attest(discovery, confirmation)
    valid = json.loads(report_json(FROZEN, discovery, confirmation, synthetic=False, **approval))
    assert valid["review_attestation"] == {
        "review_key_sha256": hashlib.sha256(approval["trusted_key"]).hexdigest(),
        "signature_hex": approval["signature"].hex(),
    }
    for credentials in ({}, {"trusted_key": approval["trusted_key"]}):
        with pytest.raises(ValueError, match="requires a trusted signature"):
            report_json(FROZEN, discovery, confirmation, synthetic=False, **credentials)
    discovery[0] = replace(discovery[0], elapsed_ms=121)
    with pytest.raises(InvalidSignature):
        report_json(FROZEN, discovery, confirmation, synthetic=False, **approval)


def test_legacy_signatures_allow_descriptive_reports_without_validated_savings():
    discovery, confirmation = measurements()
    legacy = attest(discovery, confirmation)
    report = json.loads(report_json(FROZEN, discovery, confirmation, synthetic=False, **legacy))
    assert report["review_attestation"]
    assert report["validated_savings_fraction"] is None
    assert report["reconciliations"] is None
    with pytest.raises(InvalidSignature):
        report_json(FROZEN, discovery, confirmation, synthetic=False, reconciliations=VERIFIED, **legacy)


def test_observed_signature_binds_both_reconciliations():
    discovery, confirmation = measurements()
    approval = attest(discovery, confirmation, reconciliations=VERIFIED)
    report = json.loads(report_json(FROZEN, discovery, confirmation, synthetic=False,
                                    reconciliations=VERIFIED, **approval))
    assert report["reconciliations"] == {"discovery": "1" * 64, "confirmation": "2" * 64}
    for evidence in (None, replace(VERIFIED, discovery="3" * 64), replace(VERIFIED, confirmation="3" * 64)):
        with pytest.raises(InvalidSignature):
            report_json(FROZEN, discovery, confirmation, synthetic=False, reconciliations=evidence, **approval)


@pytest.mark.parametrize("first,second,message", [
    (None, "2" * 64, "invalid benchmark reconciliation digest"),
    ("x" * 64, "2" * 64, "invalid benchmark reconciliation digest"),
    ("1" * 64, "1" * 64, "must be distinct"),
])
def test_invalid_reconciliation_digests(first, second, message):
    with pytest.raises(ValueError, match=message):
        Reconciliations(first, second)


def test_report_rejects_unvalidated_reconciliation_object():
    discovery, confirmation = measurements()
    with pytest.raises(ValueError, match="validated benchmark reconciliations"):
        report_json(FROZEN, discovery, confirmation, synthetic=True, reconciliations={})
