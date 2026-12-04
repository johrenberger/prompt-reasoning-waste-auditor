"""Verify that preflight tests detect specific spending-cap regressions."""

import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET


ROOT = Path(__file__).resolve().parents[1]
SOURCE = Path("harness/plan.py")
TEST = Path("tests/test_harness_plan.py")
WITNESS = "test_interleaved_attempts_reserve_every_cost"
MUTANTS = (
    (
        "accept one micro above the cap",
        "if reserved > budget.max_cost_micros:",
        "if reserved > budget.max_cost_micros + 1:",
        "DID NOT RAISE",
    ),
    (
        "reject a plan exactly at the cap",
        "if reserved > budget.max_cost_micros:",
        "if reserved >= budget.max_cost_micros:",
        "ValueError: planned cost exceeds budget",
    ),
    (
        "omit retry costs from the reservation",
        "reserved += attempt.max_cost_micros",
        "reserved += attempt.max_cost_micros if attempt.number == 1 else 0",
        "assert 65 == 100",
    ),
)


def run_witness(workspace, env):
    report = workspace / "witness.xml"
    report.unlink(missing_ok=True)
    result = subprocess.run(
        [
            sys.executable, "-m", "pytest", "-q",
            f"{TEST.as_posix()}::{WITNESS}", f"--junitxml={report}",
        ],
        cwd=workspace, env=env, capture_output=True, text=True, timeout=30,
    )
    cases = ET.parse(report).findall(".//testcase") if report.is_file() else []
    if len(cases) != 1 or cases[0].get("name") != WITNESS:
        raise SystemExit("Missing expected witness result:\n" + result.stdout + result.stderr)
    return result, cases[0]


def main():
    source = (ROOT / SOURCE).read_text(encoding="utf-8")
    env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
    for name in ("PYTHONPATH", "PYTEST_ADDOPTS", "PYTEST_PLUGINS"):
        env.pop(name, None)

    with tempfile.TemporaryDirectory(prefix="budget-mutants-") as directory:
        workspace = Path(directory)
        for path in (SOURCE, TEST):
            (workspace / path).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / path, workspace / path)
        target = workspace / SOURCE

        baseline, case = run_witness(workspace, env)
        if baseline.returncode != 0 or len(case):
            raise SystemExit("Budget witness baseline failed:\n" + baseline.stdout + baseline.stderr)
        print("Budget witness baseline: PASS", flush=True)

        for label, old, new, expected_failure in MUTANTS:
            if source.count(old) != 1:
                raise SystemExit(f"Stale budget mutation: {label}")
            mutated = source.replace(old, new, 1)
            compile(mutated, str(target), "exec")
            target.write_text(mutated, encoding="utf-8")
            result, case = run_witness(workspace, env)
            failure = case.find("failure")
            if (
                result.returncode != 1
                or failure is None
                or expected_failure not in failure.get("message", "")
            ):
                raise SystemExit(
                    f"Budget mutant not killed by its expected failure: {label}\n"
                    + result.stdout + result.stderr
                )
            print(f"KILLED: {label}", flush=True)


if __name__ == "__main__":
    main()
