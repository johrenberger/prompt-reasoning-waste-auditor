"""File-to-file benchmark planning and report regression tests."""

import json
from dataclasses import asdict

import pytest

from scripts import benchmark_cli
from test_benchmark import FROZEN
from test_benchmark_report import attest, measurements


def write(path, value):
    path.write_text(json.dumps(value))
    return str(path)


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDITOR_WORKSPACE", str(tmp_path))
    inputs = asdict(FROZEN)

    def write_artifact(artifact):
        path = tmp_path / artifact["label"]
        path.write_text("fixture:" + artifact["label"])
        return {"label": artifact["label"], "path": str(path)}

    for name in ("discovery", "confirmation", "models"):
        inputs[name] = [write_artifact(artifact) for artifact in inputs[name]]
    for name in ("monolithic", "hybrid", "evaluator"):
        inputs[name] = write_artifact(inputs[name])

    spec = write(tmp_path / "spec.json", inputs)
    frozen = str(tmp_path / "frozen.json")
    benchmark_cli.main(["freeze", spec, frozen])
    discovery, confirmation = measurements()
    paths = [write(tmp_path / f"{name}.json", [asdict(row) for row in cohort])
             for name, cohort in zip(("discovery", "confirmation"), (discovery, confirmation))]
    return tmp_path, inputs, frozen, paths


def test_freeze_and_report_file_roundtrip(workspace):
    root, _, frozen, paths = workspace
    design = json.loads((root / "frozen.json").read_text())
    assert design["benchmark_sha256"] == FROZEN.sha256
    assert design["plans"] == FROZEN.plans()
    args = ["report", frozen, *paths, str(root / "report.json"), "--synthetic"]
    benchmark_cli.main(args)
    report = json.loads((root / "report.json").read_text())
    assert report["benchmark_sha256"] == FROZEN.sha256
    assert report["synthetic"] and report["validated_savings_fraction"] is None
    with pytest.raises(FileExistsError):
        benchmark_cli.main(args)


def test_observed_report_requires_separately_provisioned_key(workspace, monkeypatch):
    root, _, frozen, paths = workspace
    approval = attest(*measurements())
    signature = root / "signature.hex"
    signature.write_text(approval["signature"].hex())
    args = ["report", frozen, *paths, str(root / "observed.json"), "--signature", str(signature)]
    monkeypatch.delenv("AUDITOR_BENCHMARK_REVIEW_KEY", raising=False)
    with pytest.raises(ValueError, match="trusted benchmark review key"):
        benchmark_cli.main(args)
    monkeypatch.setenv("AUDITOR_BENCHMARK_REVIEW_KEY", approval["trusted_key"].hex())
    benchmark_cli.main(args)
    report = json.loads((root / "observed.json").read_text())
    assert report["validated_savings_fraction"] is not None
    assert report["review_attestation"]["signature_hex"] == approval["signature"].hex()


@pytest.mark.parametrize("change,message", [
    (lambda value: [], "invalid frozen benchmark document"),
    (lambda value: value | {"version": True}, "unsupported frozen benchmark version"),
    (lambda value: value | {"version": 2}, "unsupported frozen benchmark version"),
    (lambda value: value | {"benchmark_sha256": "f" * 64}, "digest or schedules differ"),
    (lambda value: value | {"plans": {}}, "digest or schedules differ"),
])
def test_report_rejects_changed_frozen_document(workspace, change, message):
    root, _, _, paths = workspace
    value = json.loads((root / "frozen.json").read_text())
    altered = write(root / "altered.json", change(value))
    with pytest.raises(ValueError, match=message):
        benchmark_cli.main(["report", altered, *paths, str(root / "report.json"), "--synthetic"])


@pytest.mark.parametrize("change,message", [
    (lambda value: [], "JSON object"),
    (lambda value: value | {"extra": True}, "invalid benchmark design fields"),
    (lambda value: value | {"discovery": 1}, "expected 20 discovery"),
    (lambda value: value | {"discovery": []}, "expected 20 discovery"),
    (lambda value: value | {"evaluator": {}}, "invalid benchmark artifact record"),
    (lambda value: value | {"evaluator": None}, "invalid benchmark artifact record"),
])
def test_freeze_rejects_invalid_design(workspace, change, message):
    root, inputs, _, _ = workspace
    spec = write(root / "invalid.json", change(inputs))
    with pytest.raises(ValueError, match=message):
        benchmark_cli.main(["freeze", spec, str(root / "new.json")])


def test_freeze_rejects_large_and_external_files(workspace, monkeypatch):
    root, inputs, _, _ = workspace
    spec = str(root / "spec.json")
    output = str(root / "new.json")
    monkeypatch.setattr(benchmark_cli, "_LIMIT", 10)
    with pytest.raises(ValueError, match="exceeds size limit"):
        benchmark_cli.main(["freeze", spec, output])
    monkeypatch.setattr(benchmark_cli, "_LIMIT", 9999)
    inputs["evaluator"]["path"] = str(root.parent / "outside")
    with pytest.raises(ValueError, match="outside workspace"):
        benchmark_cli.main(["freeze", write(root / "outside.json", inputs), output])


@pytest.mark.parametrize("bad", [{}, []])
def test_report_requires_expected_measurement_count_and_shape(workspace, bad):
    root, _, frozen, paths = workspace
    discovery = write(root / "bad.json", bad)
    with pytest.raises(ValueError, match="expected 240 benchmark measurements"):
        benchmark_cli.main(["report", frozen, discovery, paths[1], str(root / "report.json"), "--synthetic"])


def test_reconcile_bundle_roundtrip(workspace):
    from test_benchmark_receipts import bundle

    root, _, frozen, paths = workspace
    attempts, budget, receipts, _ = bundle()
    evidence = write(root / "bundle.json", {
        "attempts": [asdict(attempt) for attempt in attempts],
        "budget": asdict(budget),
        "receipts": [asdict(receipt) for receipt in receipts],
    })
    output = root / "reconciliation.json"
    benchmark_cli.main(["reconcile", frozen, "discovery", paths[0], evidence, str(output)])
    assert json.loads(output.read_text())["actual_cost_micros"] == 1320
    for invalid in ([], {"attempts": []}):
        bad = write(root / "bad-bundle.json", invalid)
        with pytest.raises(ValueError, match="invalid attempt receipt bundle"):
            benchmark_cli.main(["reconcile", frozen, "discovery", paths[0], bad, str(root / "bad.json")])
