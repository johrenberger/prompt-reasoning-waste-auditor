import unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from audit import *
class Tests(unittest.TestCase):
    def setUp(self):
        self.text='Think deeply. Verify tests.'
        self.inv={'baseline_sha256':digest(self.text),'instructions':[dict(id='a',start=0,end=13,text='Think deeply.',status='TESTABLE',dependencies=[]),dict(id='b',start=14,end=27,text='Verify tests.',status='PROTECTED',dependencies=[])]}
    def test_patch(self):self.assertEqual(patch(self.text,self.inv,[{'id':'a','replacement':''}]),' Verify tests.')
    def test_protected(self):
        with self.assertRaises(ValueError):patch(self.text,self.inv,[{'id':'b','replacement':''}])
    def test_hash(self):
        with self.assertRaises(ValueError):validate('changed',self.inv)
    def test_dependency(self):
        self.inv['instructions'][1]['dependencies']=['a']
        with self.assertRaises(ValueError):patch(self.text,self.inv,[{'id':'a','replacement':''}])
    def test_schedule(self):
        args=([str(i) for i in range(20)],['a','b'],['V0','V1','V2','V3'],3,42);r=schedule(*args)
        self.assertEqual(len(r),480);self.assertEqual(len({x['run_id'] for x in r}),480);self.assertEqual(r,schedule(*args))
    def test_economics(self):self.assertEqual(economics(100,4,3)['break_even_successes'],100)
    def test_cli(self):
        import tempfile, runpy, io
        from unittest.mock import patch as mock_patch
        from contextlib import redirect_stdout
        with tempfile.TemporaryDirectory() as d:
            root=Path(d); script=Path(__file__).resolve().parents[1]/'scripts'/'audit.py'
            baseline=root/'baseline'; baseline.write_text(self.text)
            inv=root/'inventory'; inv.write_text(json.dumps(self.inv))
            edits=root/'edits'; edits.write_text(json.dumps([{'id':'a','replacement':''}]))
            manifest=root/'manifest'; manifest.write_text(json.dumps(dict(tasks=['T'],models=['A'],variants=['V0','V1'],reps=2,seed=1)))
            def run(*args):
                from types import SimpleNamespace
                out=io.StringIO()
                with mock_patch.object(sys,'argv',[str(script),*map(str,args)]), redirect_stdout(out):
                    runpy.run_path(str(script),run_name='__main__')
                return SimpleNamespace(stdout=out.getvalue())
            self.assertEqual(run('validate',baseline,inv).stdout.strip(),'PASS')
            run('patch',baseline,inv,edits,root/'variant')
            self.assertEqual((root/'variant').read_text(),' Verify tests.')
            run('schedule',manifest,root/'schedule')
            self.assertEqual(len(json.loads((root/'schedule').read_text())),4)
            self.assertEqual(json.loads(run('economics',100,4,3).stdout)['break_even_successes'],100)
    def test_cycle(self):
        self.inv['instructions'][0]['dependencies']=['b']
        self.inv['instructions'][1]['dependencies']=['a']
        with self.assertRaises(ValueError):validate(self.text,self.inv)
    def test_invalid_design(self):
        with self.assertRaises(ValueError):schedule(['T','T'],['A'],['V0'],1,1)
    def test_no_savings(self):self.assertIsNone(economics(100,3,4)['break_even_successes'])
if __name__=='__main__':unittest.main()
