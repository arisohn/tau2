"""Entrypoints for a full frozen replay, live evaluation and independent verification."""
import argparse
from collections import Counter
import csv
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import tempfile

import decision
from simulator import rewards
import evidence
from evidence import require, write_csv
import packets
import remaining
import review
import scan
from source import ROOT, EXPECTED, TOTAL, MANIFEST, verify, fingerprint, records

DEST=ROOT/'results'
FIELDS=('row_id split line source_file source_id turn domain sft_use rl_use sft_decision rl_decision '
        'sft_reason rl_reason warnings duplicate_of codex primary_code primary_note repeat_code repeat_note '
        'policy_code policy_note python_files prompt_files correct reward context_messages target_calls '
        'db_path actions primary_job repeat_job policy_job row_sha256 input_sha256 target_sha256').split()
FIELDS+=['check_'+name for name in sorted({m.__name__.split('.')[-1] for mods in scan.MODULES.values()
                                          for m in mods}|{'codex','duplicates'})]

FIELDS+=rewards.FIELDS

def dump(path,obj):
    path.write_text(json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+'\n',encoding='utf-8')

def static_rows():
    c=scan.db()
    ver=scan.code_fingerprint()
    found={}
    for split,n,h,raw,checksum in c.execute('select split,n,raw_hash,result,record_sha from audited where version=?',(ver,)):
        require(hashlib.sha256(raw.encode()).hexdigest()==checksum,'damaged checkpoint')
        r=json.loads(raw)
        require((r['split'],r['line'],r['row_sha256'])==(split,n,h),'bad record')
        require(set(r['checks'])=={m.__name__.split('.')[-1] for m in scan.MODULES[split]},'missing check')
        found[split,n]=r
    c.close()
    require(set(found)==evidence.expected_rows(),f'Incomplete static checks. Found {len(found)} of {TOTAL}')
    return [found[s,n] for s,count in EXPECTED.items() for n in range(1,count+1)]

def check_result(path,labels,expected=None):
    index=set()
    counts=Counter()
    with path.open(encoding='utf-8-sig',newline='') as f:
        reader=csv.DictReader(f)
        require(reader.fieldnames==FIELDS,'changed CSV header')
        for s,number in EXPECTED.items():
            for n,raw in records(s):
                r=next(reader,None)
                k=s,n
                require(r and k not in index and r['row_id']==f'{s}:{n:05d}' and r['split']==s and
                        r['line']==str(n) and r['source_file']==f'tau2_{s}_train.jsonl',('identity',k))
                require(r['row_sha256']==hashlib.sha256(raw).hexdigest(),('raw digest',k))
                require(all((ROOT/p).is_file() for p in (r['python_files']+'|'+r['prompt_files']).split('|')),
                        ('missing mapped file',k))
                for stage in evidence.STAGES:
                    label=labels[stage].get(k,{})
                    require(all(r[stage+'_'+f]==str(label.get(f,'')) for f in ('code','note','job')),
                            ('invalid Codex join',k))
                for mode in EXPECTED:
                    d=r[mode+'_decision']
                    require(d in (('USE','HOLD','EXCLUDE') if s==mode else ('INCOMPATIBLE',)),('decision',k))
                    require(r[mode+'_use']==str(int(d=='USE')) and r[mode+'_reason'],('invalid use flag',k))
                if expected is not None:
                    result=expected[len(index)]
                    require(all(r[f]==str(result.get(f,'')) for f in FIELDS),('row mismatch',k))
                counts[s]+=1
                index.add(k)
            require(counts[s]==number,('wrong split count',s))
        require(next(reader,None) is None,'unexpected extra line')
    require(index==evidence.expected_rows()==set(labels['primary']),'incomplete results')
    return dict(counts)

def build(destination=DEST):
    labels=evidence.load()
    rows=decision.fuse(static_rows(),labels)
    rewards.apply(rows)
    codes={**decision.catalog(),**rewards.catalog()}
    counts=Counter(c for r in rows for values in r['checks'].values() for c in values)
    require(set(counts)<=set(codes),'unknown codes')
    for code,v in codes.items():
        v['rows']=counts.get(code,0)
    summary=decision.summary(rows,labels)
    summary['simulation']=rewards.summary(rows)
    destination.mkdir(exist_ok=True,parents=True)
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        tmp=Path(tmp)
        write_csv(tmp/'audit.csv',FIELDS,rows,bom=True)
        write_csv(tmp/'codes.csv',['code','rows','file','meaning_ko'],[codes[k] for k in sorted(codes)],bom=True)
        write_csv(tmp/'use.csv',['row_id','source_file','line','source_id','turn','domain','sft_use','rl_use'],
                  [r for r in rows if r['decision']=='USE'],bom=True)
        write_csv(tmp/'rl_validation.csv',rewards.TABLE_FIELDS,
                  [r for r in rows if r.get('previous_rl_use')],bom=True)
        write_csv(tmp/'telecom_sync.csv',rewards.TABLE_FIELDS,
                  [r for r in rows if r.get('sync_role')=='RETEST'],bom=True)
        dump(tmp/'summary.json',summary)
        counts=check_result(tmp/'audit.csv',labels,rows)
        require(len(rows)==TOTAL and counts==EXPECTED,'uninspected rows')
        complete=dict(status='COMPLETE',rows=len(rows),uninspected=TOTAL-len(rows),counts=counts,
                      revision=MANIFEST['revision'],static_version=scan.code_fingerprint(),
                      evidence_sha256=fingerprint(evidence.EVIDENCE/'manifest.json'),
                      simulated=summary['simulation']['n'],simulation_pending=summary['simulation']['unexecuted'],
                      sync_retested=summary['simulation']['telecom_sync']['retested'],
                      sync_controls=summary['simulation']['telecom_sync']['regression_controls'],
                      sync_pending=summary['simulation']['telecom_sync']['pending'],
                      simulation_manifest_sha256=fingerprint(rewards.MANIFEST),
                      decisions_sha256=fingerprint(ROOT/'decision.py'),
                      files={p.name:fingerprint(p) for p in tmp.iterdir()})
        dump(tmp/'COMPLETE.json',complete)
        marker=destination/'COMPLETE.json'
        marker.unlink(missing_ok=True)
        for name in [*complete['files'],'COMPLETE.json']:
            os.replace(tmp/name,destination/name)
    print(json.dumps(complete,indent=2),flush=True)
    print(summary['splits'])

def verify_export(destination=DEST):
    verify()
    m=json.loads((destination/'COMPLETE.json').read_text())
    require(m['status']=='COMPLETE' and m['uninspected']==0 and m['rows']==TOTAL and
            m['counts']==EXPECTED and m['revision']==MANIFEST['revision'],'invalid completion')
    require(m['static_version']==scan.code_fingerprint() and m['decisions_sha256']==fingerprint(ROOT/'decision.py')
            and m['evidence_sha256']==fingerprint(evidence.EVIDENCE/'manifest.json'),'stale version')
    require(m['simulated']==1344 and m['simulation_pending']==0 and
            m['simulation_manifest_sha256']==fingerprint(rewards.MANIFEST),'incomplete simulation')
    require((m['sync_retested'],m['sync_controls'],m['sync_pending'])==(136,118,0),'missing telecom')
    require(set(m['files'])=={'audit.csv','codes.csv','use.csv','summary.json','rl_validation.csv','telecom_sync.csv'},'outputs')
    for file,h in m['files'].items():
        require(fingerprint(destination/file)==h,file+' corrupted')
    labels=evidence.load()
    counts=check_result(destination/'audit.csv',labels)
    simulations=rewards.load()
    with (destination/'audit.csv').open(encoding='utf-8-sig',newline='') as stream:
        tasks=[r for r in csv.DictReader(stream) if r['split']=='rl']
    targets=[r for r in tasks if r['previous_rl_use']=='1']
    require(len(targets)==1344 and {r['row_id'] for r in targets}==set(simulations),'wrong RL cohort')
    for r in tasks:
        key=r['row_id']
        if key not in simulations:
            require(r['rl_use']=='0' and r['sim_status']=='OUT_OF_SCOPE' and
                    r['rl_decision']==r['previous_rl_decision'],('untested decision changed',key))
            continue
        view=rewards.project(simulations[key])
        require(all(str(v)==r[k] for k,v in view.items()),('wrong simulation join',key))
        require(r['rl_use']==str(int(view['sim_status']=='PASS')) and
                r['rl_decision']==decision.grade(simulations[key][1]),('wrong release',key))
    require([{k:r[k] for k in rewards.TABLE_FIELDS} for r in targets]==
            evidence.read_csv(destination/'rl_validation.csv'),'validation index mismatch')
    fixed=[{k:r[k] for k in rewards.TABLE_FIELDS} for r in targets if r['sync_role']=='RETEST']
    require(len(fixed)==136 and all(r['pre_sync_rl_reason']=='R_SIM_SYNC' and r['rl_use']=='1'
            and r['sync_patch_required']=='1' for r in fixed) and
            fixed==evidence.read_csv(destination/'telecom_sync.csv'),'wrong retest index')
    admitted=evidence.read_csv(destination/'use.csv')
    cols=['row_id','source_file','line','source_id','turn','domain','sft_use','rl_use']
    selected=[{k:r[k] for k in cols} for r in evidence.read_csv(destination/'audit.csv')
              if '1' in (r['rl_use'],r['sft_use'])]
    require(selected==admitted,'filtered index does not reconcile')
    print('VERIFIED',counts,'unique',sum(counts.values()),'uninspected',TOTAL-sum(counts.values()))

def prepare():
    verify()
    review.DB.parent.mkdir(exist_ok=True)
    for kind in ['rl','sft']:
        review.register(kind,list(packets.packets(kind)))
    review.register('sft',list(remaining.packets()))
    c=review.connect()
    print('Primary jobs',c.execute('select kind,count(*),sum(done) from jobs group by kind').fetchall())
    c.close()

if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('command',choices=['prepare','freeze','replay','verify','verify-packets'])
    cli.add_argument('--workers',type=int,default=4)
    cli.add_argument('--out',type=Path,default=DEST)
    args=cli.parse_args()
    if args.command=='prepare': prepare()
    elif args.command=='freeze':
        verify()
        evidence.freeze()
    elif args.command=='replay':
        scan.run(workers=args.workers)
        build(args.out)
    elif args.command=='verify': verify_export(args.out)
    elif args.command=='verify-packets':
        verify()
        evidence.verify_packets(evidence.load())
        print('Verified all Codex input digests')
