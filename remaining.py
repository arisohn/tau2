"""Secondary SFT queue for rows disqualified by their source labels.

Apply exactly the same semantic rubric, separately from the primary candidates.
No label is disclosed to the reviewer. Packet digests are verified on replay.
"""
from packets import ROOT, register, render, visible
from collections import defaultdict
import json

def packets():
    dialogs=defaultdict(list)
    for n,s in enumerate((ROOT/'data/tau2_sft_train.jsonl').open(),1):
        r=json.loads(s)
        m=r['metadata']
        if not m['correct']==m['reward']==1:
            dialogs[m['source_dialog_id']].append((len(r['messages']),n,r['messages'],r['answer']))
    parts=[]
    ids={}
    size=0
    for i,(key,turns) in enumerate(sorted(dialogs.items()),1):
        turns.sort()
        _,_,h,a=turns[-1]
        trace=h+[a]
        targets={pos:n for pos,n,_,_ in turns}
        assert len(targets)==len(turns)
        for pos,n,hist,ans in turns:
            assert trace[:pos]==hist and visible(trace[pos])==visible(ans), (n,key,pos)
        k=f'd{3000+i}'
        lines=[f'{k} {key if not key.isdigit() else "telecom_"+key} targets={list(targets.values())}']
        for pos,r in enumerate(trace[1:],1):
            name=f'[{targets[pos]}]' if pos in targets else r['role'][0].upper()
            lines.append(name+' '+render(r))
        text='\n'.join(lines)
        if parts and size+len(text)>31500:
            yield '\n\n'.join(parts),ids
            parts=[];ids={};size=0
        parts.append(text);ids[k]=list(targets.values());size+=len(text)
    if parts: yield '\n\n'.join(parts),ids

if __name__=='__main__':
    jobs=list(packets())
    print('additional sft',len(jobs),max(len(p) for p,_ in jobs),sum(len(a) for _,ids in jobs for a in ids.values()))
    register('sft',jobs)
