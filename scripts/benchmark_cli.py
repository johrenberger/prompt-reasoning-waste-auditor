"""Freeze benchmark inputs and report captured evidence without dispatching models."""

import argparse
import hashlib
import json
import os
from dataclasses import asdict

from scripts.audit import load, read, workspace_file
from scripts.benchmark import Artifact, Benchmark

_GROUPS = {"discovery": 20, "confirmation": 20, "models": 2}
_SINGLE = ("monolithic", "hybrid", "evaluator")
_LIMIT = 64 * 1024 * 1024


def _artifact(record, *, freeze):
    expected = {"label", "path"} if freeze else {"label", "sha256"}
    if not isinstance(record, dict) or record.keys() != expected:
        raise ValueError("invalid benchmark artifact record")
    if not freeze:
        return Artifact(**record)
    digest = hashlib.sha256()
    size = 0
    with workspace_file(record["path"], "rb") as stream:
        for chunk in iter(lambda: stream.read(65_536), b""):
            size += len(chunk)
            if size > _LIMIT:
                raise ValueError("benchmark artifact exceeds size limit")
            digest.update(chunk)
    return Artifact(record["label"], digest.hexdigest())


def _design(record, *, freeze):
    if not isinstance(record, dict):
        raise ValueError("benchmark design must be a JSON object")
    expected = set(_GROUPS) | set(_SINGLE) | {"seed", "pairing_seed", "confirmation_cost_cap_micros"}
    if record.keys() != expected:
        raise ValueError("invalid benchmark design fields")
    for name, count in _GROUPS.items():
        if type(record[name]) is not list or len(record[name]) != count:
            raise ValueError(f"expected {count} {name} artifacts")
    fields = dict(record)
    for name in _GROUPS:
        fields[name] = tuple(_artifact(item, freeze=freeze) for item in record[name])
    for name in _SINGLE:
        fields[name] = _artifact(record[name], freeze=freeze)
    return Benchmark(**fields)


def _freeze(specification):
    benchmark = _design(load(specification), freeze=True)
    return json.dumps({
        "version": 1,
        "benchmark_sha256": benchmark.sha256,
        "design": asdict(benchmark),
        "plans": benchmark.plans(),
    }, sort_keys=True, separators=(",", ":"))


def _read_frozen(path):
    frozen = load(path)
    if not isinstance(frozen, dict) or set(frozen) != {"version", "benchmark_sha256", "design", "plans"}:
        raise ValueError("invalid frozen benchmark document")
    if type(frozen["version"]) is not int or frozen["version"] != 1:
        raise ValueError("unsupported frozen benchmark version")
    benchmark = _design(frozen["design"], freeze=False)
    if frozen["benchmark_sha256"] != benchmark.sha256 or frozen["plans"] != benchmark.plans():
        raise ValueError("frozen benchmark digest or schedules differ")

    return benchmark


def _measurements(path):
    from scripts.benchmark_report import Measurement

    rows = load(path)
    if type(rows) is not list or len(rows) != 240:
        raise ValueError("expected 240 benchmark measurements")
    return [Measurement(**row) for row in rows]


def _report(args):
    from scripts.benchmark_report import Reconciliations, report_json

    benchmark = _read_frozen(args.frozen)
    discovery, confirmation = _measurements(args.discovery), _measurements(args.confirmation)
    if bool(args.discovery_bundle) != bool(args.confirmation_bundle):
        raise ValueError("both benchmark receipt bundles are required together")
    reconciliations = None
    if args.discovery_bundle:
        reconciliations = Reconciliations(
            _reconcile_bundle(benchmark, "discovery", discovery, args.discovery_bundle)["reconciliation_sha256"],
            _reconcile_bundle(benchmark, "confirmation", confirmation, args.confirmation_bundle)["reconciliation_sha256"],
        )
    credentials = {}
    if not args.synthetic:
        key = os.environ.get("AUDITOR_BENCHMARK_REVIEW_KEY")
        if not key:
            raise ValueError("trusted benchmark review key is required")
        credentials = dict(trusted_key=bytes.fromhex(key), signature=bytes.fromhex(read(args.signature).strip()))
    return report_json(
        benchmark, discovery, confirmation, synthetic=args.synthetic,
        reconciliations=reconciliations, **credentials,
    )


def _reconcile_bundle(benchmark, phase, measurements, path):
    from harness.ledger import Receipt
    from harness.plan import Attempt, Budget
    from scripts.benchmark_receipts import reconcile

    bundle = load(path)
    if not isinstance(bundle, dict) or bundle.keys() != {"budget", "attempts", "receipts"}:
        raise ValueError("invalid attempt receipt bundle")
    return reconcile(
        benchmark, phase,
        tuple(Attempt(**row) for row in bundle["attempts"]),
        budget=Budget(**bundle["budget"]),
        receipts=(Receipt(Attempt(**row["attempt"]), row["cost_micros"]) for row in bundle["receipts"]),
        measurements=measurements,
    )


def _reconcile(args):
    result = _reconcile_bundle(
        _read_frozen(args.frozen), args.phase, _measurements(args.measurements), args.bundle,
    )
    return json.dumps(result, sort_keys=True, separators=(",", ":"))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    freeze = commands.add_parser("freeze")
    freeze.add_argument("specification")
    freeze.add_argument("output")
    report = commands.add_parser("report")
    report.add_argument("frozen")
    report.add_argument("discovery")
    report.add_argument("confirmation")
    report.add_argument("output")
    report.add_argument("--discovery-bundle")
    report.add_argument("--confirmation-bundle")
    provenance = report.add_mutually_exclusive_group(required=True)
    provenance.add_argument("--synthetic", action="store_true")
    provenance.add_argument("--signature")
    reconcile = commands.add_parser("reconcile")
    reconcile.add_argument("frozen")
    reconcile.add_argument("phase", choices=("discovery", "confirmation"))
    reconcile.add_argument("measurements")
    reconcile.add_argument("bundle")
    reconcile.add_argument("output")
    args = parser.parse_args(argv)
    if args.command == "freeze":
        result = _freeze(args.specification)
    elif args.command == "report":
        result = _report(args)
    else:
        result = _reconcile(args)
    with workspace_file(args.output, "w") as stream:
        stream.write(result + "\n")


if __name__ == "__main__":
    main()
