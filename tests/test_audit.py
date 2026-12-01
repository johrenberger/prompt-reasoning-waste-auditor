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
if __name__=='__main__':unittest.main()
