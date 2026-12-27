"""LINC open question (measurement only): inline method calls on an untyped receiver, head vs the running CPython.
Run from an empty scratch directory: python3.14 <repo>/tests/linc/untyped_inline_probe.py -> probe_results.json + a summary."""
import json, subprocess, sys, os, concurrent.futures as cf
P=os.environ.get("PYTHS_BIN") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "target", "release", "pyths")
host=json.loads(subprocess.check_output(["node","-e","""
const o={};const g=(n,p)=>{o[n]=Object.getOwnPropertyNames(p).filter(k=>{try{return typeof p[k]==='function'&&k!=='constructor'}catch(e){return false}})};
g('list',Array.prototype);g('str',String.prototype);g('int',Number.prototype);g('float',Number.prototype);g('dict',Map.prototype);g('set',Set.prototype);g('object',Object.prototype);
console.log(JSON.stringify(o))"""]))
vals={'list':'[3, 1, 2]','str':'"abc"','int':'7','float':'1.5','dict':'{"a": 1}','set':'{1, 2}','tuple':'(1, 2)'}
host['tuple']=host['list']
cases=[]
for t,v in vals.items():
    names=sorted(set(host[t])|set(host['object']))
    pyt=eval(v)
    for n in names:
        if not n.isidentifier() or hasattr(pyt,n): continue
        for ai,args in enumerate(["","0"]):
            cases.append((t,n,ai,f"def f(x):\n    return x.{n}({args})\ntry:\n    r = f({v})\n    print('VALUE', type(r).__name__, repr(r)[:80])\nexcept AttributeError as e:\n    print('AttributeError', e)\nexcept BaseException as e:\n    print('EXC', type(e).__name__)\n"))
def run(c):
    t,n,ai,src=c
    fn=f"c_{t}_{n}_{ai}.py"
    open(fn,"w").write(src)
    cp=subprocess.run([sys.executable,fn],capture_output=True,text=True).stdout.strip()
    try:
        r=subprocess.run([P,"run",fn],capture_output=True,text=True,timeout=60)
        hd=r.stdout.strip() if r.returncode==0 else "FAIL "+(r.stderr.strip().splitlines() or ["?"])[0][:150]
    except subprocess.TimeoutExpired: hd="TIMEOUT"
    os.remove(fn)
    return (t,n,ai,cp,hd)
with cf.ThreadPoolExecutor(2) as ex: res=list(ex.map(run,cases))
json.dump(res,open("probe_results.json","w"),indent=0)
eq=[r for r in res if r[3]==r[4]]
print(len(res),"cells; equal",len(eq))
import collections
kinds=collections.Counter()
for t,n,ai,cp,hd in res:
    if cp!=hd: kinds[(t, hd.split()[0])]+=1
print(sorted(kinds.items()))
