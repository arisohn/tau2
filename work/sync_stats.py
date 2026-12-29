from simulator.sync_run import *
from collections import Counter
items=[json.loads(t) for t in saved(connect()).values()]
base={x['meta']['row_id']: x['result'] for x in map(json.loads,open('evidence/rl_runs.jsonl'))}
print('completed',len(items),'identical originals',sum(r['original']['result']==base[r['meta']['row_id']] for r in items))
for b in (True,False):
 g=[r for r in items if r['target']==b]
 for mode in ('original','patched'):
  print(b,mode,'fields',Counter(tuple(x['field'] for x in r[mode]['reference']['differences']) for r in g))
  print('scores',Counter((r[mode]['result']['reference']['reward'],r[mode]['result']['noop']['reward'],r[mode]['result']['reference']['db_match']) for r in g))
  print('agent, user',Counter((r[mode]['result']['reference']['agent_db_match'],r[mode]['result']['reference']['user_db_match']) for r in g))
 print('omissions',Counter((x['name'],x['arm']['reward'],len(x['arm']['errors']),x['arm']['db_match'],x['arm']['actions_match'].count(False)) for r in g for x in r['omissions']))
 print('changes',Counter(k for r in g for name in ['reference','noop'] for k in r['original']['result'][name] if r['original']['result'][name][k]!=r['patched']['result'][name][k]))
 print('pred db change',sum(r['original'][a][k]!=r['patched'][a][k] for r in g for a in ('reference','noop') for k in ('predicted_agent','predicted_user')))
