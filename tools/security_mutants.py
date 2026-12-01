"""Run explicit security mutants in isolated temporary repository copies."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
MUTANTS = {
    "signature": ("Ed25519PublicKey.from_public_bytes(trusted_key).verify(signature,payload)", "pass"),
    "baseline": ('require(approval["baseline_sha256"]==digest(text),"approval baseline mismatch")', "pass"),
    "inventory": ('require(approval["inventory_sha256"]==digest(json.dumps(inventory,sort_keys=True,separators=(",",":"),ensure_ascii=False)),"approval inventory mismatch")', "pass"),
    "protected_span": ("require(not any(r['start']<z and a<r['end'] for a,z in protected),'approved protected span')", "pass"),
    "protected_status": ("r['status']=='TESTABLE' and not r['dependencies'] and k not in referenced", "not r['dependencies'] and k not in referenced"),
    "incoming_dependency": ("r['status']=='TESTABLE' and not r['dependencies'] and k not in referenced", "r['status']=='TESTABLE' and not r['dependencies']"),
    "run_ceiling": ('require(len(tasks)*len(models)*len(variants)*reps<=max_runs,"run ceiling exceeded")', "pass"),
    "workspace": ("require(target.is_relative_to(root),'path outside workspace')", "pass"),
    "input_ceiling": ("require(len(data)<=8_388_608,'input too large')", "pass"),
    "cycle": ("require(visited==len(graph),'dependency cycle')", "pass"),
}

def main():
    source = (ROOT / "scripts/audit.py").read_text()
    results = {}
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        shutil.copytree(ROOT / "tests", root / "tests", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "scripts", root / "scripts", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "tools", root / "tools", ignore=shutil.ignore_patterns("__pycache__"))
        shutil.copytree(ROOT / "tools", root / "tools", ignore=shutil.ignore_patterns("__pycache__"))
        target = root / "scripts/audit.py"
        env = dict(os.environ, PYTHONDONTWRITEBYTECODE="1", PYTEST_DISABLE_PLUGIN_AUTOLOAD="1")
        env.pop("PYTHONPATH", None)
        def run():
            return subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=root, env=env, capture_output=True, text=True, timeout=60)
        baseline = run()
        if baseline.returncode != 0:
            raise SystemExit("Baseline failed: " + baseline.stdout + baseline.stderr)
        for name, (old, new) in MUTANTS.items():
            if source.count(old) != 1:
                raise SystemExit("Stale mutant: " + name)
            mutated = source.replace(old, new, 1)
            compile(mutated, str(target), "exec")
            target.write_text(mutated)
            result = run()
            # Only ordinary test failures count; collection/internal errors do not.
            killed = result.returncode == 1 and "failed" in result.stdout and "ERROR collecting" not in result.stdout
            results[name] = killed
            print(name, "KILLED" if killed else "NOT KILLED", flush=True)
            if not killed:
                print(result.stdout, result.stderr)
    print(json.dumps(results, sort_keys=True))
    if not all(results.values()):
        raise SystemExit(1)

if __name__ == "__main__":
    main()
