from tau2.orchestrator.orchestrator import Orchestrator
from tau2.evaluator.evaluator import evaluate_simulation,EvaluationType,Task,registry
from tau2.domains.airline.environment import FlightDB
from tau2.domains.retail.environment import RetailDB
from tau2.domains.telecom.environment import TelecomDB
import json,pathlib,time,gc,collections
from pydantic import ValidationError
gc.disable()
for p in sorted(pathlib.Path('data/tau2_rl_database').glob('*')):
 typ=FlightDB if 'airline' in p.name else RetailDB if 'retail' in p.name else TelecomDB
 t=time.monotonic()
 try: x=typ.load(p)
 except ValidationError as ex:
  print(p.name, ex.error_count(),str(ex.errors(include_input=False)[:2])[:500]);continue
 t1=time.monotonic();h=x.get_hash();t2=time.monotonic()
 print(p.name, round(t1-t,3),round(t2-t1,3),h[:10],flush=True)
 del x; gc.collect()
cnt=collections.Counter()
for line in open('work/selected/rl.jsonl'):
 r=json.loads(line);r['evaluation_criteria']=json.loads(r['evaluation_criteria'])
 try: t=Task.model_validate(r);cnt[str(t.evaluation_criteria.reward_basis)]+=1
 except ValidationError as ex: cnt[str(ex.errors(include_input=False)[:2])[:300]]+=1
print(cnt.most_common(10))
