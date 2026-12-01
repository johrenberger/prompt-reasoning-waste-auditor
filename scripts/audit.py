"""Deterministic local utilities; Python 3.10+, standard library only."""
import argparse, hashlib, json, random, itertools, math
from collections import deque
from pathlib import Path

def require(ok, msg):
    if not ok: raise ValueError(msg)

def digest(s): return hashlib.sha256(s.encode()).hexdigest()

def validate(text, inventory):
    require(inventory['baseline_sha256']==digest(text),'baseline mismatch')
    rows=inventory['instructions']; require(isinstance(rows,list) and len(rows)<=10000,'inventory ceiling'); ids={r['id'] for r in rows}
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
    payload=json.dumps(approval,sort_keys=True,separators=(",",":"),ensure_ascii=False).encode()
    Ed25519PublicKey.from_public_bytes(trusted_key).verify(signature,payload)
    require(approval["baseline_sha256"]==digest(text),"approval baseline mismatch")
    require(approval["inventory_sha256"]==digest(json.dumps(inventory,sort_keys=True,separators=(",",":"),ensure_ascii=False)),"approval inventory mismatch")
    protected=approval["protected_spans"]
    require(isinstance(protected,list),"invalid protected spans")
    for span in protected:
        require(len(span)==2 and all(type(x)==int for x in span) and 0<=span[0]<span[1]<=len(text),"invalid protected span")
    rows=validate(text,inventory); seen=set(); changes=[]
    referenced={d for r in rows.values() for d in r['dependencies']}
    for e in edits:
        k=e['id']; require(k in rows and k not in seen,'unknown/duplicate edit');seen.add(k)
        r=rows[k]; require(r['status']=='TESTABLE' and not r['dependencies'] and k not in referenced,'protected or dependent edit')
        require(isinstance(e['replacement'],str),'replacement must be text')
        require(not any(r['start']<z and a<r['end'] for a,z in protected),'approved protected span')
        changes.append((r['start'],r['end'],e['replacement']))
    for a,b,s in sorted(changes,reverse=True):text=text[:a]+s+text[b:]
    return text

def schedule(tasks,models,variants,reps,seed,max_runs=480,experiment_id="planning"):
    require(type(reps)==int and type(max_runs)==int and 0<max_runs<=100000,"invalid ceiling")
    require(all(isinstance(x,list) and all(isinstance(v,str) and v for v in x) for x in (tasks,models,variants)),"invalid dimensions")
    require(len(tasks)*len(models)*len(variants)*reps<=max_runs,"run ceiling exceeded")
    namespace=digest(json.dumps([experiment_id,tasks,models,variants,reps,seed]))
    require(all(len(x)==len(set(x)) and x for x in (tasks,models,variants)) and reps>0,'invalid design')
    rng=random.Random(seed); blocks=list(itertools.product(tasks,models,range(1,reps+1)));rng.shuffle(blocks);out=[]
    for i,(t,m,r) in enumerate(blocks):
        order=list(variants);rng.shuffle(order)
        for j,v in enumerate(order):out.append(dict(run_id=digest(json.dumps([namespace,t,m,r,v]))[:24],block=i,position=j,task=t,model=m,repetition=r,variant=v))
    return out

def economics(audit,baseline,optimized):
    require(all(math.isfinite(x) and x>=0 for x in (audit,baseline,optimized)),'invalid cost')
    saving=baseline-optimized
    return {'saving_per_success':saving,'break_even_successes':math.ceil(audit/saving) if saving>0 else None}

def read(p):return Path(p).read_bytes().decode('utf-8')
def load(p):return json.loads(read(p))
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
        import os
        key=bytes.fromhex(os.environ['AUDITOR_TRUSTED_PUBLIC_KEY'])
        result=patch(read(a.baseline),load(a.inventory),load(a.edits),approval=load(a.approval),signature=bytes.fromhex(read(a.signature).strip()),trusted_key=key)
        with Path(a.output).open('xb') as out:out.write(result.encode())
    elif a.cmd=='schedule':
        result=schedule(**load(a.manifest))
        with Path(a.output).open('x') as out:out.write(json.dumps(result,indent=2))
    else:print(json.dumps(economics(a.audit,a.baseline,a.optimized)))
if __name__=='__main__':main()
