from pathlib import Path
from evidence import read_csv
import json
from collections import Counter
dst=Path('results')
summary=json.load(open(dst/'summary.json'))
print(summary['splits'],summary['domains']['rl'])
print(summary['simulation'])
pairs=read_csv(dst/'rl_validation.csv')
print('All flags',Counter(c for r in pairs for c in r['sim_reason'].split('|')))
print('Approved warnings',Counter(r['warnings'] for r in pairs if r['rl_use']=='1'))
print('Failures affected',Counter(r['sim_reason'] for r in pairs if r['rl_use']=='0'))
print('Examples',[(r['row_id'],r['source_id'],r['sim_reason'],r['reference_reward'],r['noop_reward']) for r in pairs if r['row_id'] in ['rl:00002','rl:00040','rl:00053','rl:00611','rl:01350'] or r['rl_decision']=='EXCLUDE'][:10])
print('DB split',Counter(r['db_path'] for r in pairs if r['rl_use']=='1'))
