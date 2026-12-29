"""Freeze and validate Codex labels. Never infer a label from absence of a note."""
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import sqlite3
from types import SimpleNamespace

from source import ROOT, EXPECTED, TOTAL, fingerprint
import packets
import remaining
import policy_review
from review import sha

STAGES=('primary','repeat','policy')
EVIDENCE=ROOT/'evidence'
PROMPTS={s:f'prompts/{s}_alignment.md' for s in EXPECTED}
POLICY='prompts/policy_review.md'

def require(expr,why):
    if not expr:
        raise ValueError(why)

def sources():
    return {p:fingerprint(ROOT/p) for p in ['source.json', *PROMPTS.values(), POLICY, 'packets.py',
             'remaining.py','policy_review.py','repeat.py','review.py']}

def expected_rows():
    return {(s,n) for s,count in EXPECTED.items() for n in range(1,count+1)}

def validate(stage,rows):
    keys=set()
    for r in rows:
        k=(r['split'],int(r['line']))
        require(k not in keys and k[0] in EXPECTED and 1<=k[1]<=EXPECTED[k[0]],(stage,k))
        keys.add(k)
        label=r['code']
        require(label in ('P','M','U','X') and bool(r['worker']), (stage,k,'invalid label'))
        require((3<=len(r['note'])<=180) if k[0]=='rl' or label!='P' else not r['note'],(stage,k,'note'))
        require(len(r['packet_sha256'])==64 and int(r['job'])>0,(stage,k,'packet missing'))
    if stage=='primary':
        require(keys==expected_rows(),'incomplete primary reviews')
    require(len(keys)>0,stage+' empty')
    return keys

def write_csv(path,fields,rows,bom=False):
    with path.open('w',encoding='utf-8-sig' if bom else 'utf-8',newline='') as f:
        w=csv.DictWriter(f,fieldnames=fields,lineterminator='\n',extrasaction='ignore')
        w.writeheader()
        w.writerows(rows)

def read_csv(path):
    with path.open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))

def snapshot(stage):
    db=ROOT/'work'/('review.sqlite' if stage=='primary' else stage+'.sqlite')
    c=sqlite3.connect(db.as_uri()+'?mode=ro',uri=True)
    jobs=c.execute("select id,kind,ids,payload,digest,done,worker from jobs order by id")
    rows=[]
    for job,kind,ids,payload,digest,done,worker in jobs:
        require(done==1 and sha(payload+ids)==digest,(stage,job,'missing or altered job'))
        labels=c.execute("select kind,n,code,note from labels where job=? order by n",(job,)).fetchall()
        expected=[n for group in json.loads(ids).values() for n in group]
        require(sorted(expected)==[n for _,n,_,_ in labels],(stage,job,'wrong rows'))
        for split,n,code,note in labels:
            require(split==kind,(stage,job,'wrong split'))
            rows.append(dict(split=kind,line=n,code=code,note=note,worker=worker,job=job,packet_sha256=digest))
    require(c.execute('select count(*) from labels').fetchone()[0]==len(rows),'orphan label')
    events=[dict(stage=stage,event=e,job=j,worker=w,epoch=t)
            for e,j,w,t in c.execute('select event,job,worker,ts from log order by rowid')]
    c.close()
    validate(stage,rows)
    return sorted(rows,key=lambda r:(r['split'],r['line'])),events

def verify_packets(all_labels):
    """Independently reconstruct inputs, including the policy selection from primary observations."""
    tmp=sqlite3.connect(':memory:')
    tmp.executescript('create table jobs(id integer primary key,kind,payload,ids);create table labels(kind,n,note);')
    tmp.executemany('insert into labels values(?,?,?)',[(s,n,r['note']) for (s,n),r in all_labels['primary'].items()])
    seen=defaultdict(set)
    def compare(stage,kind,p,ids):
        serialized=json.dumps(ids,separators=(',',':'))
        digest=sha(p+serialized)
        for nums in ids.values():
            for n in nums:
                k=(kind,n)
                require(k not in seen[stage] and all_labels[stage][k]['packet_sha256']==digest,
                        (stage,k,'changed packet or wrong row'))
                seen[stage].add(k)
        return digest,serialized
    for kind,stream in [('rl',packets.packets('rl')),('sft',packets.packets('sft')),('sft',remaining.packets())]:
        for p,ids in stream:
            digest,serialized=compare('primary',kind,p,ids)
            tmp.execute('insert into jobs(kind,payload,ids) values(?,?,?)',(kind,p,serialized))
            if kind=='rl' or digest[:2]<'08':
                compare('repeat',kind,p,ids)
    for p,ids in policy_review.packets(tmp):
        compare('policy','sft',p,ids)
    tmp.close()
    for stage in STAGES:
        require(seen[stage]==set(all_labels[stage]),stage+' unverified records')

def freeze():
    rows={};events=[]
    for stage in STAGES:
        records,log=snapshot(stage)
        rows[stage]=records
        events+=log
    data={k:{(r['split'],r['line']):r for r in vals} for k,vals in rows.items()}
    validate_raters(data)
    verify_packets(data)
    EVIDENCE.mkdir(exist_ok=True)
    paths=[]
    for stage in STAGES:
        p=EVIDENCE/(stage+'.csv')
        write_csv(p,list(rows[stage][0]),rows[stage])
        paths.append(p)
    path=EVIDENCE/'assignments.csv'
    write_csv(path,list(events[0]),events)
    paths.append(path)
    manifest=dict(engine='Codex',sources=sources(),files={p.name:fingerprint(p) for p in paths},
                  counts={s:len(rows[s]) for s in STAGES},workers=len(set(r['worker'] for r in rows['primary'])),
                  packets_verified=True)
    (EVIDENCE/'manifest.json').write_text(json.dumps(manifest,sort_keys=True,indent=2)+'\n')
    print('Frozen and matched all packet hashes',manifest['counts'],flush=True)

def load():
    m=json.loads((EVIDENCE/'manifest.json').read_text())
    require(m['sources']==sources() and m.get('packets_verified') is True,'stale evidence')
    require(set(m['files'])=={'assignments.csv',*(s+'.csv' for s in STAGES)},'missing files')
    for p,h in m['files'].items():
        require(h==fingerprint(EVIDENCE/p),p+' cache digest failed')
    out={}
    for stage in STAGES:
        rows=read_csv(EVIDENCE/(stage+'.csv'))
        require(len(validate(stage,rows))==m['counts'][stage],stage+' row count')
        out[stage]={(r['split'],int(r['line'])):r for r in rows}
    validate_raters(out)
    return out

def validate_raters(out):
    expected={k for k,r in out['primary'].items() if k[0]=='rl' or r['packet_sha256'][:2]<'08'}
    require(expected==set(out['repeat']),'wrong replication coverage')
    for k,r in out['repeat'].items():
        first=out['primary'][k]
        require(first['worker']!=r['worker'] and first['packet_sha256']==r['packet_sha256'],(k,'re-rating'))
    require(len({r['worker'] for rows in out.values() for r in rows.values()})<=100,'worker cap')
