"""LINC: classify tests/differential/run.mjs main vs head. usage: corpus_main_vs_head.py <main.log> <head.log> [out.json]
REGRESSION = fails on head only (REFUSED with its LINC key, compile or run tier, or DIFFERENT); FIXED = fails on main only."""
import re,sys,json,collections
def parse(p):
    s=open(p,encoding='utf-8',errors='replace').read()
    parts=re.split(r'(?m)^  - ([A-Za-z0-9_.\-]+): ',s)
    return {parts[i]:parts[i+1] for i in range(1,len(parts)-1,2)}
M=parse(sys.argv[1]); H=parse(sys.argv[2])
fixed=sorted(set(M)-set(H)); reg=sorted(set(H)-set(M)); both=sorted(set(M)&set(H))
def cause(t):
    # the key of the refusal's own message (`PythscribeRefused: LINC:...` / `error: LINC:...`), never the template
    # literal of the runtime source line node quotes above it (`LINC:T:${kind}.*#escape`)
    k=re.search(r'(?:PythscribeRefused|error): (LINC:[A-Z]:[^\s:"\\$]+(?:#\w+)?)',t) or re.search(r'()LINC:[A-Z]:[^\s:"\\$]+(?:#\w+)?',t)
    tier='compile' if 'compile error' in t or 'pyths compile' in t or re.search(r'error: LINC',t) else 'run'
    if k: return ('REFUSED',tier,k.group(1) or k.group(0))
    # a refusal the row's program CAUGHT and printed by class name only (`PythscribeRefused | ...`): the multi-test
    # `mt_dict_<i|s>_<view>` rows exercise one dict view each, kept beyond its expression: that view's escape key
    if 'PythscribeRefused |' in t and CUR[0] is not None:
        m2=re.match(r'mt_dict_[is]_(items|keys|values)$',CUR[0])
        if m2: return ('REFUSED','run-caught','LINC:T:dict_%s.*#escape'%m2.group(1))
    m=re.search(r"(\w+Error\w*: [^\n]{0,90})",t)
    return ('DIFFERENT','run',m.group(1) if m else t[:100].replace('\n',' '))
cls=collections.defaultdict(list)
CUR=[None]
for i in reg:
    CUR[0]=i
    cls[cause(H[i])].append(i)
CUR[0]=None
print('main: fail',len(M),'| head: fail',len(H),'| FIXED',len(fixed),'| REGRESSION',len(reg),'| failing on both',len(both))
for k,v in sorted(cls.items(), key=lambda x:(x[0][1],-len(x[1]))): print('%4d | %s | %s | %s | %s'%(len(v),k[0],k[1],k[2],' '.join(v[:3])))
changed_both=[i for i in both if cause(H[i])[0]=='REFUSED']
print('failing on both, now a LINC refusal on head (INTENDED):',len(changed_both),changed_both[:5])
json.dump({'fixed':fixed,'regression':[(list(k),v) for k,v in cls.items()],'both':both,'intended':[(i,cause(H[i])[2]) for i in changed_both]},open(sys.argv[3] if len(sys.argv)>3 else 'linc_corpus_classify.json','w'),indent=1)
