"""Fail closed on missing or inconclusive mutation results."""
import sys
import xml.etree.ElementTree as ET

root = ET.parse(sys.argv[1]).getroot()
cases = root.findall(".//testcase")
killed = sum(not any(case.find(tag) is not None for tag in ("failure", "error", "skipped")) for case in cases)
total = len(cases)
print(f"Mutation score: {killed}/{total}")
if not total or killed * 100 < total * 90:
    raise SystemExit("Mutation score below 90%")
