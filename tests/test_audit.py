import unittest,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
from audit import *
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from cryptography.exceptions import InvalidSignature
import pytest

def signed(text, inv, spans=None):
    key=Ed25519PrivateKey.generate()
    approval=dict(baseline_sha256=digest(text),inventory_sha256=digest(json.dumps(inv,sort_keys=True,separators=(",",":"),ensure_ascii=False)),protected_spans=spans or [])
    return dict(approval=approval,signature=key.sign(json.dumps(approval,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()),trusted_key=key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw))

def approved_patch(text,inv,edits):return patch(text,inv,edits,**signed(text,inv))
class Tests(unittest.TestCase):
    def setUp(self):
        self.text='Think deeply. Verify tests.'
        self.inv={'baseline_sha256':digest(self.text),'instructions':[dict(id='a',start=0,end=13,text='Think deeply.',status='TESTABLE',dependencies=[]),dict(id='b',start=14,end=27,text='Verify tests.',status='PROTECTED',dependencies=[])]}
    def test_patch(self):self.assertEqual(approved_patch(self.text,self.inv,[{'id':'a','replacement':''}]),' Verify tests.')
    def test_protected(self):
        with self.assertRaises(ValueError):approved_patch(self.text,self.inv,[{'id':'b','replacement':''}])
    def test_hash(self):
        with self.assertRaises(ValueError):validate('changed',self.inv)
    def test_dependency(self):
        self.inv['instructions'][1]['dependencies']=['a']
        with self.assertRaises(ValueError):approved_patch(self.text,self.inv,[{'id':'a','replacement':''}])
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
                with mock_patch.dict(__import__('os').environ,{'AUDITOR_WORKSPACE':str(root)}), mock_patch.object(sys,'argv',[str(script),*map(str,args)]), redirect_stdout(out):
                    runpy.run_path(str(script),run_name='__main__')
                return SimpleNamespace(stdout=out.getvalue())
            self.assertEqual(run('validate',baseline,inv).stdout.strip(),'PASS')
            auth=signed(self.text,self.inv)
            approval=root/'approval'; approval.write_text(json.dumps(auth['approval']))
            sig=root/'signature'; sig.write_text(auth['signature'].hex())
            import os
            with mock_patch.dict(os.environ,{'AUDITOR_TRUSTED_PUBLIC_KEY':auth['trusted_key'].hex()}):
                run('patch',baseline,inv,edits,root/'variant',approval,sig)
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

def test_signed_protection():
    text='abc'; inv=dict(baseline_sha256=digest(text),instructions=[dict(id='a',start=0,end=3,text=text,status='TESTABLE',dependencies=[])])
    edits=[dict(id='a',replacement='')]
    auth=signed(text,inv,[[0,3]])
    with pytest.raises(ValueError,match='approved protected'):patch(text,inv,edits,**auth)
    auth['approval']['protected_spans']=[]
    with pytest.raises(InvalidSignature):patch(text,inv,edits,**auth)
    auth=signed(text,inv)
    inv['instructions'][0]['status']='PROTECTED'
    with pytest.raises(ValueError,match='inventory mismatch'):patch(text,inv,edits,**auth)
def test_run_ceiling():
    with pytest.raises(ValueError,match='run ceiling'):schedule(['T'],['M'],['V'],481,1)
    assert schedule(['T'],['M'],['V'],1,1,experiment_id='a')!=schedule(['T'],['M'],['V'],1,1,experiment_id='b')

@pytest.mark.parametrize('bad',[None,{}, {'baseline_sha256':'x','instructions':[]}])
def test_invalid_inventory(bad):
    with pytest.raises(ValueError):validate('abc',bad)

@pytest.mark.parametrize('field,value',[('id',[]),('start',True),('dependencies',['x','x']),('dependencies',None),('status',[])])
def test_invalid_instruction(field,value):
    inv=dict(baseline_sha256=digest('abc'),instructions=[dict(id='a',start=0,end=3,text='abc',status='TESTABLE',dependencies=[])])
    inv['instructions'][0][field]=value
    with pytest.raises(ValueError):validate('abc',inv)

def test_workspace(tmp_path,monkeypatch):
    root=tmp_path/'root';root.mkdir()
    monkeypatch.setenv('AUDITOR_WORKSPACE',str(root))
    outside=tmp_path/'outside';outside.write_text('secret')
    (root/'link').symlink_to(outside)
    for path in (outside,root/'link',root/'..'/'outside'):
        with pytest.raises(ValueError,match='outside workspace'):read(path)
    large=root/'large';large.write_bytes(b'x'*8388609)
    with pytest.raises(ValueError,match='too large'):read(large)

def test_invalid_seed():
    with pytest.raises(ValueError):schedule(['T'],['M'],['V'],1,True)

def test_approval_baseline_binding():
    text='abc'
    inv=dict(baseline_sha256=digest(text),instructions=[dict(id='a',start=0,end=3,text=text,status='TESTABLE',dependencies=[])])
    key=Ed25519PrivateKey.generate()
    auth=signed(text,inv)
    auth['approval']['baseline_sha256']=digest('different')
    auth['signature']=key.sign(json.dumps(auth['approval'],sort_keys=True,separators=(",",":"),ensure_ascii=False).encode())
    auth['trusted_key']=key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)
    with pytest.raises(ValueError,match='approval baseline mismatch'):
        patch(text,inv,[dict(id='a',replacement='')],**auth)

def test_wrong_signer():
    text='abc'
    inv=dict(baseline_sha256=digest(text),instructions=[])
    auth=signed(text,inv)
    auth['trusted_key']=Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)
    with pytest.raises(InvalidSignature):
        patch(text,inv,[],**auth)
