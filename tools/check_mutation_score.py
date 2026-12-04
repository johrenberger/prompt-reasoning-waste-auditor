"""Conservative score from complete Mutmut progress and XML evidence."""
import re
import sys
from pathlib import Path
import xml.etree.ElementTree as ET

if len(sys.argv) not in (4, 5):
    raise SystemExit("Expected mutation XML, progress log, results report, and optional source path")
source = re.escape(sys.argv[4] if len(sys.argv) == 5 else "scripts/audit.py")

root = ET.parse(sys.argv[1]).getroot()
cases = root.findall(".//testcase")
total = len(cases)
log = Path(sys.argv[2]).read_text(encoding="utf-8")
matches = re.findall(r"(\d+)/(\d+)\s+🎉\s*(\d+)\s+⏰\s*(\d+)\s+🤔\s*(\d+)\s+🙁\s*(\d+)\s+🔇\s*(\d+)", log)
if not matches:
    raise SystemExit("Missing mutation progress")
done, population, killed, timeout, suspicious, survived, skipped = map(int, matches[-1])
if not total or done != population or population != total or killed + timeout + suspicious + survived + skipped != total:
    raise SystemExit("Incomplete mutation accounting")
if len({case.get("name") for case in cases}) != total:
    raise SystemExit("Duplicate mutation cases")
failures = sum(case.find("failure") is not None for case in cases)
errors = sum(case.find("error") is not None for case in cases)
omitted = sum(case.find("skipped") is not None for case in cases)
if failures != survived or errors or omitted or timeout or skipped:
    raise SystemExit("Contradictory or inconclusive mutation evidence")
if any(not re.fullmatch(r"Mutant #\d+", case.get("name", "")) for case in cases):
    raise SystemExit("Invalid mutation identity")
report = Path(sys.argv[3]).read_text(encoding="utf-8")
groups = {}
for match in re.finditer(rf"^(Suspicious|Survived) [^\n]+ \((\d+)\)\s*\n---- {source} \((\d+)\) ----\s*\n([\d, \-]+)$", report, re.M):
    kind, count, file_count, ids = match.groups()
    if kind in groups:
        raise SystemExit("Duplicate result group")
    values = set()
    for token in ids.split(","):
        bounds = list(map(int, token.strip().split("-")))
        if len(bounds) > 2 or not 1 <= bounds[0] <= bounds[-1] <= total:
            raise SystemExit("Invalid result range")
        for identity in range(bounds[0], bounds[-1] + 1):
            if identity in values:
                raise SystemExit("Duplicate result identity")
            values.add(identity)
    if len(values) != int(count) or count != file_count:
        raise SystemExit("Invalid result count")
    groups[kind] = values
survivors = groups.get("Survived", set())
suspects = groups.get("Suspicious", set())
failed_ids = {int(case.get("name").split("#")[1]) for case in cases if case.find("failure") is not None}
all_ids = {int(case.get("name").split("#")[1]) for case in cases}
if all_ids != set(range(1,total+1)) or survivors != failed_ids or len(suspects) != suspicious or len(survivors) != survived or suspects & survivors or not suspects <= all_ids:
    raise SystemExit("Mutation identity reconciliation failed")
if killed * 100 < total * 90:
    raise SystemExit("Mutation score below 90%")
print(f"Confirmed mutation score: {killed}/{total} ({100*killed/total:.2f}%)")
