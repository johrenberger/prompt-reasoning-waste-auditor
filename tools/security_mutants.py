"""Run explicit security mutants in isolated temporary repository copies."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
MUTANTS = {
    "signature": ("Ed25519PublicKey.from_public_bytes(trusted_key).verify(signature,payload)", "pass"),
    "baseline": ('require(approval["baseline_sha256"]==digest(text),"approval baseline mismatch")', "pass"),
    "inventory": ('require(approval["inventory_sha256"]==digest(json.dumps(inventory,sort_keys=True,separators=(",",":"),ensure_ascii=False)),"approval inventory mismatch")', "pass"),
    "protected_span": ("require(index == 0 or ends[index - 1] <= start, 'approved protected span')", "pass"),
    "protected_status": ("r['status']=='TESTABLE' and not r['dependencies'] and k not in referenced", "not r['dependencies'] and k not in referenced"),
    "incoming_dependency": ("r['status']=='TESTABLE' and not r['dependencies'] and k not in referenced", "r['status']=='TESTABLE' and not r['dependencies']"),
    "run_ceiling": ('require(run_count <= max_runs, "run ceiling exceeded")', "pass"),
    "schedule_label_ceiling": ("require(label_bytes <= MAX_SCHEDULE_LABEL_BYTES, 'schedule labels too large')", "pass"),
    "workspace": ("require(target.is_relative_to(root),'path outside workspace')", "pass"),
    "hardlink": ("require(info.st_nlink == 1, 'workspace file must have one link')", "pass"),
    "regular_file": ("require(stat.S_ISREG(info.st_mode), 'workspace file must be regular')", "pass"),
    "input_ceiling": ("require(len(data)<=8_388_608,'input too large')", "pass"),
    "unique_json_fields": ('require(key not in result, "duplicate JSON object field")', "pass"),
    "json_nesting_ceiling": ('require(depth <= MAX_JSON_DEPTH, "JSON nesting exceeds parser limits")', "pass"),
    "cycle": ("require(visited==len(graph),'dependency cycle')", "pass"),
}


# Each mutant must fail the test that exercises the removed check.
WITNESSES = {
    "signature": ("test_wrong_signer", "DID NOT RAISE"),
    "baseline": ("test_approval_baseline_binding", "DID NOT RAISE"),
    "inventory": ("test_signed_inventory_relabeling", "DID NOT RAISE"),
    "protected_span": ("test_nested_protected_spans", "DID NOT RAISE"),
    "protected_status": ("Tests::test_protected", "ValueError not raised"),
    "incoming_dependency": ("Tests::test_dependency", "ValueError not raised"),
    "run_ceiling": ("test_run_ceiling", "DID NOT RAISE"),
    "schedule_label_ceiling": ("test_schedule_serialized_label_ceiling", "allocation attempted before serialized label ceiling validation"),
    "workspace": ("test_workspace_boundaries", "DID NOT RAISE"),
    "hardlink": ("test_hardlink_input_rejected", "DID NOT RAISE"),
    "regular_file": ("test_fifo_input_rejected", "DID NOT RAISE"),
    "input_ceiling": ("test_workspace_boundaries", "DID NOT RAISE"),
    "unique_json_fields": ("test_strict_json_documents", "DID NOT RAISE"),
    "json_nesting_ceiling": ("test_strict_json_documents", "DID NOT RAISE"),
    "cycle": ("test_deep_dependency_chain", "DID NOT RAISE"),
}

def main():
    source = (ROOT / "scripts/audit.py").read_text()
    results = {}
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for name in ("adapters", "harness", "registry", "scripts", "tests", "tools"):
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns("__pycache__"))
        target = root / "scripts/audit.py"
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
        env.pop("PYTHONPATH", None)
        def run(*args):
            return subprocess.run(
                [sys.executable, "-m", "pytest", "-q", *args],
                cwd=root, env=env, capture_output=True, text=True, timeout=60,
            )

        baseline = run("tests")
        if baseline.returncode != 0:
            raise SystemExit("Baseline failed: " + baseline.stdout + baseline.stderr)
        for name, (old, new) in MUTANTS.items():
            if source.count(old) != 1:
                raise SystemExit("Stale mutant: " + name)
            mutated = source.replace(old, new, 1)
            compile(mutated, str(target), "exec")
            target.write_text(mutated)
            witness, expected_failure = WITNESSES[name]
            report = root / "witness.xml"
            report.unlink(missing_ok=True)
            result = run(f"tests/test_audit.py::{witness}", f"--junitxml={report}")
            killed = False
            if result.returncode == 1 and report.is_file():
                cases = ET.parse(report).findall(".//testcase")
                if len(cases) == 1 and cases[0].get("name") == witness.split("::")[-1]:
                    failure = cases[0].find("failure")
                    killed = failure is not None and expected_failure in failure.get("message", "")
            results[name] = killed
            print(name, "KILLED" if killed else "NOT KILLED", flush=True)
            if not killed:
                print(result.stdout, result.stderr)
    print(json.dumps(results, sort_keys=True))
    if not all(results.values()):
        raise SystemExit(1)

if __name__ == "__main__":
    main()
