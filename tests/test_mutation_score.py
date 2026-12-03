import subprocess
import sys
from pathlib import Path
import pytest

CHECKER = Path(__file__).resolve().parents[1] / "tools/check_mutation_score.py"

@pytest.mark.parametrize("killed,suspicious,survived,failures,expected", [
    (9,0,1,1,0),
    (8,0,2,2,1),
    (10,0,0,10,1),
    (9,1,0,0,0),
    (9,0,1,0,1),
])
def test_mutation_evidence(tmp_path,killed,suspicious,survived,failures,expected):
    xml = tmp_path / "mutation.xml"
    log = tmp_path / "progress.txt"
    report = tmp_path / "results.txt"
    groups = []
    if survived:
        groups.append(f"Survived 🙁 ({survived})\n\n---- scripts/audit.py ({survived}) ----\n\n1-{survived}\n")
    if suspicious:
        groups.append("Suspicious 🤔 (1)\n\n---- scripts/audit.py (1) ----\n\n10\n")
    report.write_text("\n".join(groups), encoding="utf-8")
    cases = [f'<testcase name="Mutant #{i+1}">'+('<failure/>' if i < failures else '')+'</testcase>' for i in range(10)]
    xml.write_text('<testsuites>'+''.join(cases)+'</testsuites>')
    log.write_text(f'10/10 🎉 {killed} ⏰ 0 🤔 {suspicious} 🙁 {survived} 🔇 0',encoding='utf-8')
    result = subprocess.run([sys.executable,str(CHECKER),str(xml),str(log),str(report)],capture_output=True,text=True)
    assert result.returncode == expected, result.stdout + result.stderr

@pytest.mark.parametrize("survivor,suspect,expected", [(1,2,0),(2,1,1),(1,1,1),(1,21,1),("1, 1",2,1)])
def test_individual_mutation_reconciliation(tmp_path,survivor,suspect,expected):
    xml=tmp_path/"mutation.xml"
    log=tmp_path/"progress.txt"
    report=tmp_path/"results.txt"
    xml.write_text("<testsuites>"+''.join(f'<testcase name="Mutant #{i}">'+("<failure/>" if i==1 else "")+"</testcase>" for i in range(1,21))+"</testsuites>")
    log.write_text("20/20 🎉 18 ⏰ 0 🤔 1 🙁 1 🔇 0",encoding="utf-8")
    report.write_text(f"Suspicious 🤔 (1)\n\n---- scripts/audit.py (1) ----\n\n{suspect}\n\nSurvived 🙁 (1)\n\n---- scripts/audit.py (1) ----\n\n{survivor}\n",encoding="utf-8")
    result=subprocess.run([sys.executable,str(CHECKER),str(xml),str(log),str(report)],capture_output=True,text=True)
    assert result.returncode==expected,result.stdout+result.stderr
    assert ("Confirmed mutation score" in result.stdout) == (expected == 0)
