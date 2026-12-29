from simulator.engine import *
from time import monotonic
sample={}
for line in open('work/selected/rl.jsonl'):
 r=json.loads(line); k=r['user_scenario']['instructions']['domain']
 b=json.loads(r['evaluation_criteria']).get('reward_basis',[])
 sample.setdefault(k+str(b),line)
for k,line in sample.items():
 t=monotonic()
 res=run_one(line)
 for x in ['reference','noop']:
  res[x].pop('retail_observations',None);res[x].pop('responses_sha256')
 print(k,monotonic()-t,json.dumps(res)[:2000],flush=True)
