import json,hashlib,csv,zipfile
from pathlib import Path
from collections import Counter
from itertools import zip_longest
from evidence import read_csv
from source import ROOT, fingerprint

previous=json.load(open('simulator/previous.json'))
old=Path('work/rebuilt')
for name,h in previous['files'].items(): assert fingerprint(old/name)==h,name
before=read_csv(old/'audit.csv')
after=read_csv(ROOT/'results/audit.csv')
assert len(after)==len(before)==35513
pairs=read_csv(ROOT/'results/rl_validation.csv')
assert len(pairs)==1344
by_id={r['row_id']:r for r in pairs}
for a,b in zip(before,after,strict=True):
 assert a['row_id']==b['row_id']
 if a['rl_use']=='0':
  assert all(b[k]==v for k,v in a.items()),a['row_id']
 else:
  assert all(b[k]==v for k,v in a.items() if k not in ('rl_use','rl_decision','rl_reason','warnings','python_files'))
  assert b['previous_rl_use']=='1' and b['previous_rl_decision']=='USE'
  assert b['row_id'] in by_id
  assert all(b[k]==v for k,v in by_id[b['row_id']].items())
assert [r['row_id'] for r in before if r['rl_use']=='1']==list(by_id)
rl=[r for r in after if r['rl_use']=='1']
assert len(rl)==len(set(r['source_id'] for r in rl))
assert len([r for r in after if r['sft_use']=='1'])==19080
assert all((r['sim_status'],r['reference_reward'],r['noop_reward'],r['tool_errors'],r['gold_errors'])==('PASS','1','0','','') for r in rl)
assert fingerprint(ROOT/'work/selected/sft.jsonl')=='684386b81394677a5b80df5410f43656f6712a1123abd862775759ec1fe0adad'
with zipfile.ZipFile(ROOT/'tau2-selected.zip') as z:
 assert z.read('tau2-selected/use.csv')==(ROOT/'results/use.csv').read_bytes()
 assert z.read('tau2-selected/rl_rewards.csv')==(ROOT/'work/selected/rl_rewards.csv').read_bytes()
 vals=read_csv(ROOT/'work/selected/rl_rewards.csv')
 for log,r in zip(vals,rl,strict=True):
  assert all(log[k]==r[k] for k in log) and log['sim_status']=='PASS'
 from source import MANIFEST
 for file,meta in MANIFEST['files'].items():
  if file.startswith('tau2_rl_database/'):
   with z.open('tau2-selected/'+file) as db:assert hashlib.file_digest(db,'sha256').hexdigest()==meta['sha256']
 with z.open('tau2-selected/sft.jsonl') as f:
  assert hashlib.file_digest(f,'sha256').hexdigest()==fingerprint(ROOT/'work/selected/sft.jsonl')
 rls=z.read('tau2-selected/rl.jsonl')
 assert rls==(ROOT/'work/selected/rl.jsonl').read_bytes()
 for line,m in zip(rls.splitlines(keepends=True),rl,strict=True):
  row=json.loads(line)
  assert hashlib.sha256(line).hexdigest()==m['row_sha256'] and row['id']==m['source_id']
  assert 'tau2-selected/'+row['db_path'] in z.namelist()
print('Prior scope 1344, final RL',len(rl),'SFT 19080 identical, no decision change outside cohort.')
print(Counter((r['domain'],r['sim_status']) for r in pairs))
