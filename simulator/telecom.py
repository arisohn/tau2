"""Isolated counterfactual probe. Does not change any original task or its score."""
import json
from collections import Counter
from simulator.run import candidates, connect, version, completed, encode, digest, runtime
from source import ROOT
from evidence import require

PATH=ROOT/'evidence/telecom_probe.jsonl'

def collect():
    runtime()
    from simulator.engine import run_one
    original=completed(connect(),version())
    rows=[]
    for meta,raw in candidates():
        if meta['domain']!='telecom':
            continue
        key=meta['row_id']
        original_run=original[key]['result']
        data=json.loads(raw)
        criteria=json.loads(data['evaluation_criteria'])
        if 'reward_basis' in criteria:
            continue
        require(bool(criteria.get('env_assertions')),'no assertions')
        criteria['reward_basis']=['ENV_ASSERTION']
        data['evaluation_criteria']=json.dumps(criteria,ensure_ascii=False)
        probe=run_one(json.dumps(data))
        for condition in ('reference','noop'):
            for name in ('termination','calls','errors','responses_sha256','assertions','actions_match',
                         'agent_db_match','user_db_match','db_match','match_after_sync','gold_errors'):
                require(original_run[condition][name]==probe[condition][name],(key,name))
        rows.append(dict(row_id=key,source_id=meta['source_id'],input_sha256=meta['row_sha256'],
                         probe_basis=probe['basis'],reference=probe['reference']['reward'],
                         noop=probe['noop']['reward'],response_sha256=digest(encode(probe['reference']['responses_sha256']))))
    require(len(rows)==195,'missing telecom cases')
    tmp=PATH.with_suffix('.part')
    tmp.write_text(''.join(encode(x)+'\n' for x in rows))
    tmp.replace(PATH)
    print('Telecom sensitivity',Counter((r['reference'],r['noop']) for r in rows))

if __name__=='__main__':
    collect()
