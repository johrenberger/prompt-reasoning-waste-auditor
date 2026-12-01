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
    cases = [f'<testcase name="Mutant #{i}">'+('<failure/>' if i < failures else '')+'</testcase>' for i in range(10)]
    xml.write_text('<testsuites>'+''.join(cases)+'</testsuites>')
    log.write_text(f'10/10 🎉 {killed} ⏰ 0 🤔 {suspicious} 🙁 {survived} 🔇 0',encoding='utf-8')
    result = subprocess.run([sys.executable,str(CHECKER),str(xml),str(log)],capture_output=True,text=True)
    assert result.returncode == expected, result.stdout + result.stderr
