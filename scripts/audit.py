"""Deterministic local utilities; Python 3.10+, standard library only."""
import argparse, hashlib, json, random, itertools, math
from pathlib import Path

def require(ok, msg):
    if not ok: raise ValueError(msg)

def digest(s): return hashlib.sha256(s.encode()).hexdigest()

def validate(text, inventory):
    require(inventory['baseline_sha256']==digest(text),'baseline mismatch')
    rows=inventory['instructions']; ids={r['id'] for r in rows}
    require(len(ids)==len(rows),'duplicate IDs')
    end=0
    for r in sorted(rows,key=lambda r:r['start']):
        a,b=r['start'],r['end']
        require(type(a)==type(b)==int and end<=a<b<=len(text),'invalid/overlapping spans')
        require(text[a:b]==r['text'],'span mismatch'); end=b
        require(r['status'] in {'TESTABLE','PROTECTED','DEPENDENT','UNRESOLVED','CONDITIONAL'},'invalid status')
        require(set(r['dependencies'])<=ids and r['id'] not in r['dependencies'],'invalid dependency')
    graph={r['id']:r['dependencies'] for r in rows}
    active=set(); done=set()
    def visit(k):
        require(k not in active,'dependency cycle')
        if k in done:return
        active.add(k)
        for d in graph[k]:visit(d)
        active.remove(k);done.add(k)
    for k in graph:visit(k)
    return {r['id']:r for r in rows}

def patch(text, inventory, edits):
    rows=validate(text,inventory); seen=set(); changes=[]
    referenced={d for r in rows.values() for d in r['dependencies']}
    for e in edits:
        k=e['id']; require(k in rows and k not in seen,'unknown/duplicate edit');seen.add(k)
        r=rows[k]; require(r['status']=='TESTABLE' and not r['dependencies'] and k not in referenced,'protected or dependent edit')
        require(isinstance(e['replacement'],str),'replacement must be text')
        changes.append((r['start'],r['end'],e['replacement']))
    for a,b,s in sorted(changes,reverse=True):text=text[:a]+s+text[b:]
    return text

def schedule(tasks,models,variants,reps,seed):
    require(all(len(x)==len(set(x)) and x for x in (tasks,models,variants)) and reps>0,'invalid design')
    rng=random.Random(seed); blocks=list(itertools.product(tasks,models,range(1,reps+1)));rng.shuffle(blocks);out=[]
    for i,(t,m,r) in enumerate(blocks):
        order=list(variants);rng.shuffle(order)
        for j,v in enumerate(order):out.append(dict(run_id=digest(json.dumps([t,m,r,v]))[:24],block=i,position=j,task=t,model=m,repetition=r,variant=v))
    return out

def economics(audit,baseline,optimized):
    require(all(math.isfinite(x) and x>=0 for x in (audit,baseline,optimized)),'invalid cost')
    saving=baseline-optimized
    return {'saving_per_success':saving,'break_even_successes':math.ceil(audit/saving) if saving>0 else None}

def read(p):return Path(p).read_bytes().decode('utf-8')
def load(p):return json.loads(read(p))
def main():
    p=argparse.ArgumentParser();s=p.add_subparsers(dest='cmd',required=True)
    for cmd,args in [('validate',['baseline','inventory']),('patch',['baseline','inventory','edits','output']),('schedule',['manifest','output'])]:
        q=s.add_parser(cmd)
        for a in args:q.add_argument(a)
    q=s.add_parser('economics')
    for a in ('audit','baseline','optimized'):q.add_argument(a,type=float)
    a=p.parse_args()
    if a.cmd=='validate':validate(read(a.baseline),load(a.inventory));print('PASS')
    elif a.cmd=='patch':
        result=patch(read(a.baseline),load(a.inventory),load(a.edits));Path(a.output).open('xb').write(result.encode())
    elif a.cmd=='schedule':Path(a.output).open('x').write(json.dumps(schedule(**load(a.manifest)),indent=2))
    else:print(json.dumps(economics(a.audit,a.baseline,a.optimized)))
if __name__=='__main__':main()
