"""Deterministic local utilities; Python 3.10+, standard library only."""
import argparse, hashlib, json, random, itertools, math
import os
import re
import stat
from bisect import bisect_left
from collections import deque
from contextlib import contextmanager
from fractions import Fraction
from pathlib import Path

MAX_PATCH_BYTES = 8_388_608
MAX_PROTECTED_SPANS = 10_000
MAX_SCHEDULE_LABEL_BYTES = 16_777_216
MAX_JSON_DEPTH = 64

def require(ok, msg):
    if not ok: raise ValueError(msg)

def digest(s): return hashlib.sha256(s.encode()).hexdigest()

def validate(text, inventory):
    require(isinstance(text,str) and isinstance(inventory,dict) and set(inventory)=={'baseline_sha256','instructions'},'invalid inventory schema')
    require(inventory['baseline_sha256']==digest(text),'baseline mismatch')
    rows=inventory['instructions']; require(isinstance(rows,list) and len(rows)<=10000,'inventory ceiling');
    for r in rows:
        require(isinstance(r,dict) and set(r)=={'id','start','end','text','status','dependencies'},'invalid instruction schema')
        require(isinstance(r['id'],str) and bool(r['id']) and isinstance(r['text'],str) and isinstance(r['status'],str),'invalid instruction types')
        require(type(r['start'])==type(r['end'])==int,'invalid offsets')
        ds=r['dependencies']
        require(isinstance(ds,list) and all(isinstance(d,str) for d in ds) and len(ds)==len(set(ds)),'invalid dependency types')
    ids={r['id'] for r in rows}
    require(len(ids)==len(rows),'duplicate IDs')
    end=0
    for r in sorted(rows,key=lambda r:r['start']):
        a,b=r['start'],r['end']
        require(type(a)==type(b)==int and end<=a<b<=len(text),'invalid/overlapping spans')
        require(text[a:b]==r['text'],'span mismatch'); end=b
        require(r['status'] in {'TESTABLE','PROTECTED','DEPENDENT','UNRESOLVED','CONDITIONAL'},'invalid status')
        require(set(r['dependencies'])<=ids and r['id'] not in r['dependencies'],'invalid dependency')
    graph={r['id']:r['dependencies'] for r in rows}
    reverse={k:[] for k in graph}
    counts={k:len(ds) for k,ds in graph.items()}
    for k,ds in graph.items():
        for d in ds:reverse[d].append(k)
    ready=deque(k for k in graph if counts[k]==0)
    visited=0
    while ready:
        k=ready.popleft();visited+=1
        for child in reverse[k]:
            counts[child]-=1
            if counts[child]==0:ready.append(child)
    require(visited==len(graph),'dependency cycle')
    return {r['id']:r for r in rows}

def patch(text, inventory, edits, *, approval, signature, trusted_key):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    require(isinstance(approval,dict) and set(approval)=={'baseline_sha256','inventory_sha256','protected_spans'},'invalid approval schema')
    require(isinstance(edits,list) and len(edits)<=10000,'invalid edits')
    protected=approval["protected_spans"]
    require(isinstance(protected,list) and len(protected)<=MAX_PROTECTED_SPANS,"invalid protected spans")
    payload=json.dumps(approval,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
    Ed25519PublicKey.from_public_bytes(trusted_key).verify(signature,payload)
    require(approval["baseline_sha256"]==digest(text),"approval baseline mismatch")
    require(approval["inventory_sha256"]==digest(json.dumps(inventory,sort_keys=True,separators=(",",":"),ensure_ascii=False)),"approval inventory mismatch")
    for span in protected:
        require(isinstance(span,list) and len(span)==2 and all(type(x)==int for x in span) and 0<=span[0]<span[1]<=len(text),"invalid protected span")
    # Prefix maxima retain overlap information even for nested signed spans.
    starts = []
    ends = []
    for start, end in sorted(protected):
        starts.append(start)
        ends.append(max(end, ends[-1]) if ends else end)
    rows=validate(text,inventory); seen=set(); changes=[]
    output_bytes = len(text.encode())
    referenced={d for r in rows.values() for d in r['dependencies']}
    for e in edits:
        require(isinstance(e,dict) and set(e)=={'id','replacement'} and isinstance(e['id'],str),'invalid edit schema')
        k=e['id']; require(k in rows and k not in seen,'unknown/duplicate edit');seen.add(k)
        r=rows[k]; require(r['status']=='TESTABLE' and not r['dependencies'] and k not in referenced,'protected or dependent edit')
        require(isinstance(e['replacement'],str),'replacement must be text')
        start, end = r['start'], r['end']
        index = bisect_left(starts, end)
        require(index == 0 or ends[index - 1] <= start, 'approved protected span')
        output_bytes += len(e['replacement'].encode()) - len(r['text'].encode())
        changes.append((start, end, e['replacement']))
    require(output_bytes <= MAX_PATCH_BYTES, 'patch output too large')
    pieces = []
    cursor = 0
    for start, end, replacement in sorted(changes):
        pieces.extend((text[cursor:start], replacement))
        cursor = end
    pieces.append(text[cursor:])
    return ''.join(pieces)

def schedule(tasks,models,variants,reps,seed,max_runs=480,experiment_id="planning"):
    require(type(reps)==int and type(max_runs)==int and 0<max_runs<=100000,"invalid ceiling")
    require(all(isinstance(x,list) and all(isinstance(v,str) and v for v in x) for x in (tasks,models,variants)),"invalid dimensions")
    run_count = len(tasks) * len(models) * len(variants) * reps
    require(run_count <= max_runs, "run ceiling exceeded")
    require(type(seed)==int and isinstance(experiment_id,str) and bool(experiment_id),'invalid experiment identity')
    require(all(len(x)==len(set(x)) and x for x in (tasks,models,variants)) and reps>0,'invalid design')
    # The CLI emits ASCII JSON. Count quoted and escaped labels as they
    # appear in every run, before allocating the Cartesian product.
    label_bytes = sum(
        (run_count // len(dimension)) * sum(len(json.dumps(label)) for label in dimension)
        for dimension in (tasks, models, variants)
    )
    require(label_bytes <= MAX_SCHEDULE_LABEL_BYTES, 'schedule labels too large')
    namespace=digest(json.dumps([experiment_id,tasks,models,variants,reps,seed]))
    rng=random.Random(seed); blocks=list(itertools.product(tasks,models,range(1,reps+1)));rng.shuffle(blocks);out=[]
    for i,(t,m,r) in enumerate(blocks):
        order=list(variants);rng.shuffle(order)
        for j,v in enumerate(order):out.append(dict(run_id=digest(json.dumps([namespace,t,m,r,v]))[:24],block=i,position=j,task=t,model=m,repetition=r,variant=v))
    return out

def economics(audit,baseline,optimized):
    require(all(math.isfinite(x) and x>=0 for x in (audit,baseline,optimized)),'invalid cost')
    saving = baseline - optimized
    break_even = None
    if saving > 0:
        # Preserve the exact ratio when float division overflows or underflows.
        ratio = audit / saving
        if math.isfinite(ratio) and (ratio > 0 or audit == 0):
            break_even = math.ceil(ratio)
        else:
            break_even = math.ceil(Fraction(audit) / Fraction(saving))
    return {'saving_per_success': saving, 'break_even_successes': break_even}

def workspace_root():
    return Path(os.environ.get('AUDITOR_WORKSPACE', os.getcwd())).resolve(strict=True)

def workspace_path(p, root=None):
    if root is None:
        root = workspace_root()
    target=Path(p).resolve()
    require(target.is_relative_to(root),'path outside workspace')
    return target

@contextmanager
def workspace_file(p, mode):
    # Keep each lookup relative to a directory descriptor and refuse links
    # introduced after workspace_path resolves the original path.
    root = workspace_root()
    parts = workspace_path(p, root).relative_to(root).parts
    require(parts, 'workspace file required')
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    directory = os.open(root, directory_flags)
    try:
        for component in parts[:-1]:
            child = os.open(component, directory_flags, dir_fd=directory)
            os.close(directory)
            directory = child
        flags = os.O_RDONLY if mode == 'rb' else os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(parts[-1], flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600, dir_fd=directory)
        try:
            info = os.fstat(fd)
            require(stat.S_ISREG(info.st_mode), 'workspace file must be regular')
            require(info.st_nlink == 1, 'workspace file must have one link')
            with os.fdopen(fd, mode, closefd=False) as stream:
                yield stream
        finally:
            os.close(fd)
    finally:
        os.close(directory)

def read(p):
    with workspace_file(p, 'rb') as stream:
        data=stream.read(8_388_609)
    require(len(data)<=8_388_608,'input too large')
    return data.decode('utf-8')
def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON object field")
        result[key] = value
    return result


def _reject_json_constant(_value):
    raise ValueError("nonstandard JSON numeric constant")


def _check_json_depth(data):
    depth = 0
    quoted = False
    # Consume escapes together so escaped quotes never end a string.
    for match in re.finditer(r'\\.|["{}\[\]]', data, re.DOTALL):
        token = match.group()
        if token == '"':
            quoted = not quoted
        elif not quoted:
            if token in ("{", "["):
                depth += 1
                require(depth <= MAX_JSON_DEPTH, "JSON nesting exceeds parser limits")
            elif token in ("}", "]"):
                depth -= 1


def load(p):
    data = read(p)
    _check_json_depth(data)
    return json.loads(data, object_pairs_hook=_unique_object, parse_constant=_reject_json_constant)


def schedule_manifest(manifest):
    required = {"tasks", "models", "variants", "reps", "seed"}
    allowed = required | {"max_runs", "experiment_id"}
    require(isinstance(manifest, dict) and required <= manifest.keys() <= allowed, "invalid schedule manifest schema")
    return schedule(**manifest)


def main():
    p=argparse.ArgumentParser();s=p.add_subparsers(dest='cmd',required=True)
    for cmd,args in [('validate',['baseline','inventory']),('patch',['baseline','inventory','edits','output','approval','signature']),('schedule',['manifest','output'])]:
        q=s.add_parser(cmd)
        for a in args:q.add_argument(a)
    q=s.add_parser('economics')
    for a in ('audit','baseline','optimized'):q.add_argument(a,type=float)
    a=p.parse_args()
    if a.cmd=='validate':validate(read(a.baseline),load(a.inventory));print('PASS')
    elif a.cmd=='patch':
        key=bytes.fromhex(os.environ['AUDITOR_TRUSTED_PUBLIC_KEY'])
        result=patch(read(a.baseline),load(a.inventory),load(a.edits),approval=load(a.approval),signature=bytes.fromhex(read(a.signature).strip()),trusted_key=key)
        with workspace_file(a.output, 'wb') as out:out.write(result.encode())
    elif a.cmd=='schedule':
        result=schedule_manifest(load(a.manifest))
        with workspace_file(a.output, 'w') as out:out.write(json.dumps(result,indent=2))
    else:print(json.dumps(economics(a.audit,a.baseline,a.optimized)))
if __name__=='__main__':main()
