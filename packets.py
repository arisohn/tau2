"""Deterministic visible-context packets. Numeric keys are original physical lines."""
from review import ROOT,register
import json, collections,sys

def compact(obj):
    return json.dumps(obj,ensure_ascii=False,separators=(',',':'))
def trim(x):
    if isinstance(x,dict): return {k:trim(v) for k,v in x.items() if k!='action_id' and v not in (None,[],{})}
    if isinstance(x,list): return [trim(y) for y in x]
    return x
def rl():
    for n,s in enumerate((ROOT/'data/tau2_rl_train.jsonl').open(),1):
        r=json.loads(s)
        q={k:r.get(k) for k in ['id','user_scenario','initial_state','ticket']}
        q['reward']=json.loads(r['evaluation_criteria'])
        yield 'r'+str(n),[n],str(n)+' '+compact(trim(q))
def visible(m):
    return {k:v for k,v in m.items() if k in ['role','content','tool_calls','name'] and v}
def render(m):
    text=m.get('content') or ''
    if m['role']=='tool':
        try:
            t=json.loads(text)
            if isinstance(t,list) and t and isinstance(t[0],list) and all(isinstance(y,list) for y in t):
                # Lossless dictionary encoding for repeated flight legs.
                unique={}
                routes=[]
                for route in t:
                    routes.append([unique.setdefault(compact(segment),len(unique)) for segment in route])
                t={'segments_indexed_from_0':[json.loads(k) for k in unique],'routes':routes}
            return compact(t)
        except ValueError: pass
    calls=[x.get('function',x) for x in m.get('tool_calls') or []]
    return compact(text)+(' '+compact(calls) if calls else '')
def sft():
    dialogs=collections.defaultdict(list)
    for n,s in enumerate((ROOT/'data/tau2_sft_train.jsonl').open(),1):
        r=json.loads(s)
        m=r['metadata']
        if m['correct']==m['reward']==1:
            dialogs[m['source_dialog_id']].append((len(r['messages']),n,r['messages'],r['answer']))
    for i,(key,turns) in enumerate(sorted(dialogs.items()),1):
        turns.sort()
        _,_,h,a=turns[-1]
        trace=h+[a]
        targets={pos:n for pos,n,_,_ in turns}
        assert len(targets)==len(turns)
        for pos,n,hist,ans in turns:
            assert trace[:pos]==hist and visible(trace[pos])==visible(ans), (n,key,pos)
        k=f'd{i}'
        lines=[f'{k} {key if not key.isdigit() else "telecom_"+key} targets={list(targets.values())}']
        for pos,r in enumerate(trace[1:],1):
            name=f'[{targets[pos]}]' if pos in targets else r['role'][0].upper()
            lines.append(name+' '+render(r))
        yield k,list(targets.values()),'\n'.join(lines)
def packets(kind):
    group=[];ids={};size=0
    for key,rows,text in (rl() if kind=='rl' else sft()):
        if group and size+len(text)>31500:
            yield '\n\n'.join(group),ids
            group=[];ids={};size=0
        group.append(text);ids[key]=rows;size+=len(text)
    if group: yield '\n\n'.join(group),ids
if __name__=='__main__':
    for kind in sys.argv[1:] or ('rl','sft'):
        items=list(packets(kind))
        print(kind,len(items),sum(len(t) for t,_ in items),max(len(t) for t,_ in items),sum(len(a) for _,ids in items for a in ids.values()),flush=True)
        register(kind,items)
