"""Probe whether omission of a reference human handoff changes the original reward."""
import json
from collections import Counter
from simulator.run import candidates, runtime, encode
from source import ROOT
from evidence import require

PATH=ROOT/'evidence/transfer_probe.jsonl'
NAME='transfer_to_human_agents'

def collect():
    runtime()
    from simulator.engine import rollout, Task
    rows=[]
    for meta,raw in candidates():
        r=json.loads(raw)
        r['evaluation_criteria']=json.loads(r['evaluation_criteria'])
        task=Task.model_validate(r)
        before=task.evaluation_criteria.actions
        if not any(a.name==NAME for a in before):
            continue
        # Preserve original reward, alter only the policy trajectory.
        actions=[a for a in before if a.name!=NAME]
        obs=rollout(task,meta['domain'],meta['db_path'],actions)
        obs.pop('retail_observations',None)
        require(obs['calls']==len(actions),'incomplete trace')
        rows.append(dict(row_id=meta['row_id'],source_id=meta['source_id'],
                         input_sha256=meta['row_sha256'],result=obs))
    tmp=PATH.with_suffix('.part')
    tmp.write_text(''.join(encode(x)+'\n' for x in rows))
    tmp.replace(PATH)
    print('Transfer omitted',len(rows),Counter(r['result']['reward'] for r in rows))

if __name__=='__main__':
    collect()
