import sqlite3
from collections import Counter
import json
c=sqlite3.connect('work/rewards.sqlite')
n=0
counts=Counter()
for key,r in c.execute("select row_id,result from runs"):
 x=json.loads(r)['result']
 a=x['reference']
 b=x['noop']
 counts[(x['domain'],int(a['reward']),int(b['reward']))]+=1
 if a['errors'] or a['gold_errors'] or b['reward']==1:
  print(key,x['task'],a['errors'][:1],a['gold_errors'][:1],a['reward'],b['reward'])
 n+=1
print(n,counts)
