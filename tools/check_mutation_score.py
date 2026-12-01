"""Conservative score from complete Mutmut progress and XML evidence."""
import re
import sys
import xml.etree.ElementTree as ET

root = ET.parse(sys.argv[1]).getroot()
cases = root.findall(".//testcase")
total = len(cases)
log = open(sys.argv[2], encoding="utf-8").read()
matches = re.findall(r"(\d+)/(\d+)\s+🎉\s*(\d+)\s+⏰\s*(\d+)\s+🤔\s*(\d+)\s+🙁\s*(\d+)\s+🔇\s*(\d+)", log)
if not matches:
    raise SystemExit("Missing mutation progress")
done, population, killed, timeout, suspicious, survived, skipped = map(int, matches[-1])
if not total or done != population or population != total or killed + timeout + suspicious + survived + skipped != total:
    raise SystemExit("Incomplete mutation accounting")
if len({case.get("name") for case in cases}) != total:
    raise SystemExit("Duplicate mutation cases")
print(f"Confirmed mutation score: {killed}/{total} ({100*killed/total:.2f}%)")
if killed * 100 < total * 90:
    raise SystemExit("Mutation score below 90%")
