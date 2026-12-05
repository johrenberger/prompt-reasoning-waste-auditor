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

def exact_error(message, fn, *args, **kwargs):
    with pytest.raises(ValueError) as exc:
        fn(*args, **kwargs)
    assert str(exc.value) == message

def inventory_for(text='abc'):
    return dict(baseline_sha256=digest(text), instructions=[
        dict(id=str(i), start=i, end=i+1, text=c, status='TESTABLE', dependencies=[])
        for i,c in enumerate(text)])

def test_inventory_boundaries():
    text='x'*10000
    inv=inventory_for(text)
    assert len(validate(text,inv))==10000
    text+='x'
    exact_error('inventory ceiling',validate,text,inventory_for(text))
    inv=inventory_for()
    inv['instructions']=()
    exact_error('inventory ceiling',validate,'abc',inv)
    exact_error('invalid inventory schema',validate,'abc',{})
    exact_error('baseline mismatch',validate,'xyz',inventory_for())

@pytest.mark.parametrize('field,value,message',[
    ('extra',1,'invalid instruction schema'),('id','','invalid instruction types'),
    ('text',None,'invalid instruction types'),('end',True,'invalid offsets'),
    ('dependencies',[1],'invalid dependency types'),('id','1','duplicate IDs'),
    ('end',0,'invalid/overlapping spans'),('start',-1,'invalid/overlapping spans'),
    ('end',4,'invalid/overlapping spans'),('text','z','span mismatch'),
    ('status','UNKNOWN','invalid status'),('dependencies',['missing'],'invalid dependency'),
    ('dependencies',['0'],'invalid dependency')])
def test_inventory_rejections(field,value,message):
    inv=inventory_for()
    inv['instructions'][0][field]=value
    exact_error(message,validate,'abc',inv)

@pytest.mark.parametrize('status',['TESTABLE','PROTECTED','DEPENDENT','UNRESOLVED','CONDITIONAL'])
def test_valid_status(status):
    inv=inventory_for()
    inv['instructions'][0]['status']=status
    assert validate('abc',inv)['0']['status']==status

def test_dependency_dag():
    inv=inventory_for()
    inv['instructions'][2]['dependencies']=['0','1']
    inv['instructions'][1]['dependencies']=['0']
    assert set(validate('abc',inv))=={'0','1','2'}
    exact_error('protected or dependent edit',approved_patch,'abc',inv,[dict(id='2',replacement='')])
    inv['instructions'][0]['dependencies']=['2']
    exact_error('dependency cycle',validate,'abc',inv)

def test_edit_boundaries():
    inv=inventory_for()
    for edits in ((),[{}]*10001):
        exact_error('invalid edits',approved_patch,'abc',inv,edits)
    for edits,msg in [
        ([dict(id='0',replacement='',extra=1)],'invalid edit schema'),
        ([dict(id='missing',replacement='')],'unknown/duplicate edit'),
        ([dict(id='0',replacement='')]*2,'unknown/duplicate edit'),
        ([dict(id='0',replacement=1)],'replacement must be text')]:
        exact_error(msg,approved_patch,'abc',inv,edits)
    assert approved_patch('abc',inv,[dict(id='0',replacement='long'),dict(id='2',replacement='')])=='longb'
    text='x'*10000
    assert approved_patch(text,inventory_for(text),[dict(id=str(i),replacement='') for i in range(10000)])==''

def test_signed_boundaries():
    inv=inventory_for('ébc')
    auth=signed('ébc',inv,[[1,2]])
    assert patch('ébc',inv,[dict(id='0',replacement='A'),dict(id='2',replacement='C')],**auth)=='AbC'
    exact_error('approved protected span',patch,'ébc',inv,[dict(id='1',replacement='')],**auth)
    for spans in ([[0,0]],[[0,4]],[[-1,1]],[[True,2]],[[0]],['ab']):
        exact_error('invalid protected span',patch,'ébc',inv,[],**signed('ébc',inv,spans))
    exact_error('invalid protected spans',patch,'ébc',inv,[],**signed('ébc',inv,'bad'))
    auth=signed('ébc',inv)
    auth['approval']['extra']=1
    exact_error('invalid approval schema',patch,'ébc',inv,[],**auth)
    auth=signed('ébc',inv)
    auth['approval']=dict(reversed(list(auth['approval'].items())))
    assert patch('ébc',inv,[],**auth)=='ébc'

@pytest.mark.parametrize('kw,msg',[
    ({'max_runs':0},'invalid ceiling'),({'max_runs':100001},'invalid ceiling'),
    ({'max_runs':True},'invalid ceiling'),({'reps':True},'invalid ceiling'),
    ({'tasks':('T',)},'invalid dimensions'),({'tasks':[1]},'invalid dimensions'),
    ({'tasks':['']},'invalid dimensions'),({'tasks':[]},'invalid design'),
    ({'reps':0},'invalid design'),({'experiment_id':''},'invalid experiment identity'),
    ({'seed':True},'invalid experiment identity'),({'models':['M','N'],'max_runs':1},'run ceiling exceeded'),
    ({'variants':['V','W'],'max_runs':1},'run ceiling exceeded')])
def test_schedule_rejections(kw,msg):
    args=dict(tasks=['T'],models=['M'],variants=['V'],reps=1,seed=1)
    args.update(kw)
    exact_error(msg,schedule,**args)

def test_schedule_contract():
    args=(['T'],['M'],['V'],1,1)
    for ceiling in (1,100000):
        rows=schedule(*args,max_runs=ceiling)
        namespace=hashlib.sha256(json.dumps(['planning',*args]).encode()).hexdigest()
        expected=hashlib.sha256(json.dumps([namespace,'T','M',1,'V']).encode()).hexdigest()[:24]
        assert rows==[dict(run_id=expected,block=0,position=0,task='T',model='M',repetition=1,variant='V')]

def test_economics_contract():
    assert economics(5,3,1)==dict(saving_per_success=2,break_even_successes=3)
    assert economics(0,1,0)==dict(saving_per_success=1,break_even_successes=0)
    assert economics(1,1,1)==dict(saving_per_success=0,break_even_successes=None)
    for bad in (-1,float('inf'),float('nan')):
        exact_error('invalid cost',economics,bad,1,0)

def test_economics_ratio_overflow():
    audit = float.fromhex('0x1p1023')
    saving = float.fromhex('0x1p-100')
    assert economics(audit, saving, 0)['break_even_successes'] == 2**1123
    assert economics(saving, audit, 0)['break_even_successes'] == 1

def test_workspace_boundaries(tmp_path,monkeypatch):
    monkeypatch.setenv('AUDITOR_WORKSPACE',str(tmp_path))
    p=tmp_path/'limit'
    p.write_bytes(b'x'*8388608)
    assert len(read(p))==8388608
    p.write_bytes(b'x'*8388610)
    exact_error('input too large',read,p)
    exact_error('path outside workspace',workspace_path,tmp_path.parent)
    monkeypatch.setenv('AUDITOR_WORKSPACE',str(tmp_path/'missing'))
    with pytest.raises(FileNotFoundError):
        workspace_path(p)

def test_signed_inventory_relabeling():
    text='abc'
    inv=inventory_for(text)
    inv['instructions'][0]['status']='PROTECTED'
    auth=signed(text,inv)
    inv['instructions'][0]['status']='TESTABLE'
    exact_error('approval inventory mismatch',patch,text,inv,[dict(id='0',replacement='')],**auth)

def test_deep_dependency_chain():
    text='x'*2000
    inv=inventory_for(text)
    for i in range(1,2000):
        inv['instructions'][i]['dependencies']=[str(i-1)]
    assert len(validate(text,inv))==2000
    inv['instructions'][0]['dependencies']=['1999']
    exact_error('dependency cycle',validate,text,inv)

def test_schedule_rejects_before_allocation(monkeypatch):
    import audit
    def forbidden(*args,**kwargs):
        pytest.fail('allocation attempted before ceiling validation')
    monkeypatch.setattr(audit.itertools,'product',forbidden)
    exact_error('run ceiling exceeded',schedule,['T'],['M'],['V'],10**12,1)

def test_schedule_serialized_label_ceiling(monkeypatch):
    import audit

    tasks, models, variants = ['é', '"'], ['M'], ['V', 'W', 'X']
    args = (tasks, models, variants, 2, 1)
    rows = schedule(*args)
    label_bytes = sum(
        len(json.dumps(row[field]))
        for row in rows
        for field in ('task', 'model', 'variant')
    )
    monkeypatch.setattr(audit, 'MAX_SCHEDULE_LABEL_BYTES', label_bytes)
    assert schedule(*args) == rows
    monkeypatch.setattr(audit, 'MAX_SCHEDULE_LABEL_BYTES', label_bytes - 1)

    def forbidden(*args, **kwargs):
        pytest.fail('allocation attempted before serialized label ceiling validation')

    monkeypatch.setattr(audit.itertools, 'product', forbidden)
    exact_error('schedule labels too large', schedule, *args)

def test_cli_output_authority(tmp_path,monkeypatch):
    import audit
    root=tmp_path/'workspace'
    root.mkdir()
    monkeypatch.setenv('AUDITOR_WORKSPACE',str(root))
    manifest=root/'manifest.json'
    manifest.write_text(json.dumps(dict(tasks=['T'],models=['M'],variants=['V'],reps=1,seed=1)))
    outside=tmp_path/'outside'
    outside.write_text('unchanged')
    link=root/'link'
    link.symlink_to(outside)
    for target in (outside,link,root/'..'/'outside'):
        monkeypatch.setattr(sys,'argv',['audit','schedule',str(manifest),str(target)])
        exact_error('path outside workspace',audit.main)
        assert outside.read_text()=='unchanged'
    existing=root/'existing'
    existing.write_text('unchanged')
    monkeypatch.setattr(sys,'argv',['audit','schedule',str(manifest),str(existing)])
    with pytest.raises(FileExistsError):
        audit.main()
    assert existing.read_text()=='unchanged'

def test_patch_output_byte_ceiling(monkeypatch):
    import audit

    monkeypatch.setattr(audit, 'MAX_PATCH_BYTES', 4)
    inv = inventory_for()
    edits = [dict(id='0', replacement='éé'), dict(id='2', replacement='')]
    exact_error('patch output too large', approved_patch, 'abc', inv, edits)
    edits.append(dict(id='1', replacement=''))
    assert approved_patch('abc', inv, edits) == 'éé'


def test_nested_protected_spans():
    text = 'abcdef'
    inv = inventory_for(text)
    auth = signed(text, inv, [[2, 3], [0, 5]])
    exact_error('approved protected span', patch, text, inv, [dict(id='4', replacement='')], **auth)
    assert patch(text, inv, [dict(id='5', replacement='')], **auth) == 'abcde'


def test_protected_span_count_ceiling(monkeypatch):
    import audit

    monkeypatch.setattr(audit, 'MAX_PROTECTED_SPANS', 1)
    text = 'abc'
    inv = inventory_for(text)
    exact_error('invalid protected spans', patch, text, inv, [], **signed(text, inv, [[0, 1], [1, 2]]))


def test_hardlink_input_rejected(tmp_path, monkeypatch):
    import os

    root = tmp_path / 'root'
    root.mkdir()
    monkeypatch.setenv('AUDITOR_WORKSPACE', str(root))
    outside = tmp_path / 'outside'
    outside.write_text('fixture')
    link = root / 'hardlink'
    os.link(outside, link)
    exact_error('workspace file must have one link', read, link)


def test_fifo_input_rejected(tmp_path, monkeypatch):
    import os

    monkeypatch.setenv('AUDITOR_WORKSPACE', str(tmp_path))
    pipe = tmp_path / 'pipe'
    os.mkfifo(pipe)
    real_open = os.open

    def require_nonblocking_fifo(path, flags, *args, **kwargs):
        if path == pipe.name:
            assert flags & os.O_NONBLOCK
        return real_open(path, flags, *args, **kwargs)

    monkeypatch.setattr(os, 'open', require_nonblocking_fifo)
    exact_error('workspace file must be regular', read, pipe)


def test_workspace_nested_paths(tmp_path, monkeypatch):
    from audit import workspace_file

    monkeypatch.setenv('AUDITOR_WORKSPACE', str(tmp_path))
    folder = tmp_path / 'nested'
    folder.mkdir()
    path = folder / 'data'
    with workspace_file(path, 'w') as stream:
        stream.write('fixture')
    assert read(path) == 'fixture'
    assert path.stat().st_mode & 0o777 == 0o600
    exact_error('workspace file required', read, tmp_path)


def test_strict_json_documents(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDITOR_WORKSPACE", str(tmp_path))
    path = tmp_path / "input.json"
    for content, message in (
        ('{"seed":1,"seed":2}', "duplicate JSON object field"),
        ('{"instructions":[{"status":"PROTECTED","status":"TESTABLE"}]}', "duplicate JSON object field"),
        ('{"seed":NaN}', "nonstandard JSON numeric constant"),
        ('{"seed":Infinity}', "nonstandard JSON numeric constant"),
        ('[' * 65 + '0' + ']' * 65, "JSON nesting exceeds parser limits"),
    ):
        path.write_text(content)
        exact_error(message, load, path)
    path.write_text('{"outer":{"seed":0},"seed":1}')
    assert load(path) == {"outer": {"seed": 0}, "seed": 1}
    literal = '"' + "[{" * 100 + "\\"
    path.write_text(json.dumps(literal))
    assert load(path) == literal
    path.write_text("[" * 64 + "0" + "]" * 64)
    assert load(path) == json.loads(path.read_text())
    path.write_text(r'\[')
    with pytest.raises(json.JSONDecodeError):
        load(path)


def test_schedule_manifest_requires_declared_fields():
    valid = dict(tasks=["T"], models=["M"], variants=["V"], reps=1, seed=7)
    assert schedule_manifest(valid) == schedule(**valid)
    assert schedule_manifest(dict(valid, max_runs=1, experiment_id="frozen")) == (
        schedule(**valid, max_runs=1, experiment_id="frozen")
    )
    for invalid in ([], None, {key: value for key, value in valid.items() if key != "seed"},
                    dict(valid, unexpected=True)):
        exact_error("invalid schedule manifest schema", schedule_manifest, invalid)


def test_malformed_schedule_creates_no_output(tmp_path, monkeypatch):
    monkeypatch.setenv("AUDITOR_WORKSPACE", str(tmp_path))
    manifest = tmp_path / "manifest.json"
    output = tmp_path / "schedule.json"
    monkeypatch.setattr(sys, "argv", ["audit", "schedule", str(manifest), str(output)])
    for content, message in (
        ('{"tasks":["T"],"models":["M"],"variants":["V"],"reps":1,"seed":1,"seed":2}',
         "duplicate JSON object field"),
        ("[]", "invalid schedule manifest schema"),
    ):
        manifest.write_text(content)
        exact_error(message, main)
        assert not output.exists()
