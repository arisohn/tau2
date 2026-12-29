"""Execute all selected tasks on the official engine. Atomic per-row checkpoints."""
import argparse
from collections import Counter
import hashlib
import importlib.metadata
import json
import os
import sys
from pathlib import Path
from concurrent.futures import ProcessPoolExecutor, as_completed
from multiprocessing import get_context
import sqlite3
from source import ROOT, MANIFEST, records, verify_file, fingerprint
from evidence import read_csv, require

DIR=ROOT/'simulator'
INDEX=ROOT/'evidence/rl_candidates.csv'
OUT=ROOT/'work/rewards.sqlite'
COMMIT='f8de30c298689cbe0117d76a378e7315a17e5bd8'
INDEX_SHA='c028c0f8b550f506db7e409403807be4f7a866a9d913d2ac6ba00fc8fab7f83e'

def encode(data):
    return json.dumps(data,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)

def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()

def version():
    return digest(encode([COMMIT,INDEX_SHA,*[fingerprint(p) for p in (
        DIR/'engine.py',DIR/'requirements.txt',DIR/'upstream.json',ROOT/'source.json')]]))

def candidates():
    require(fingerprint(INDEX)==INDEX_SHA,'candidate list changed')
    selected=read_csv(INDEX)
    require(len(selected)==len({r['row_id'] for r in selected})==1344,'wrong candidates')
    require(Counter(x['domain'] for x in selected)=={'airline':740,'retail':350,'telecom':254},'wrong domains')
    source=dict(records('rl'))
    for meta in selected:
        n=int(meta['line'])
        row=source[n]
        require(meta['row_id']==f'rl:{n:05d}' and hashlib.sha256(row).hexdigest()==meta['row_sha256'],'source mismatch')
        r=json.loads(row)
        require(r['id']==meta['source_id'] and r['db_path']==meta['db_path'] and r['db_path'] in MANIFEST['files']
                and r['user_scenario']['instructions']['domain']==meta['domain'],'bad binding')
        yield meta,row

def runtime():
    for name in MANIFEST['files']:
        if name!='tau2_sft_train.jsonl':
            require(verify_file(name),name)
    for name,h in json.loads((DIR/'upstream.json').read_text()).items():
        require(fingerprint(ROOT/'work/tau2'/name)==h,name)
    for line in (DIR/'requirements.txt').read_text().splitlines():
        name,v=line.split('==')
        if name!='pip':
            require(importlib.metadata.version(name)==v,'wrong version '+name)

def connect():
    db=sqlite3.connect(OUT,timeout=60)
    db.execute('pragma journal_mode=wal')
    db.execute('pragma synchronous=FULL')
    db.execute('create table if not exists runs(version,row_id,result,checksum,primary key(version,row_id))')
    return db

def completed(db,ver):
    return {rid:json.loads(text) for rid,text,h in db.execute(
        'select row_id,result,checksum from runs where version=?',(ver,)) if digest(text)==h}

def status():
    if not OUT.exists():
        print('Saved 0 pairs, missing 1344')
        return
    db=connect()
    saved=completed(db,version())
    db.close()
    ids={m['row_id'] for m in read_csv(INDEX)}
    require(set(saved)<=ids,'unexpected checkpoint')
    counts=Counter((r['meta']['domain'],int(r['result']['reference']['reward']),
                    int(r['result']['noop']['reward'])) for r in saved.values())
    print('Saved',len(saved),'pairs, missing',len(ids-set(saved)))
    for (domain,ref,noop),n in sorted(counts.items()):
        print(domain,'reference',ref,'no-op',noop,'rows',n)

def main(workers,limit,rerun=False):
    runtime()
    from simulator.engine import run_one
    db=connect()
    ver=version()
    available=completed(db,ver)
    cases=list(candidates())
    pending=[(m,line) for m,line in cases if m['row_id'] not in available or rerun]
    # Small telecom snapshots first, then interleave different-sized DBs in original order.
    pending.sort(key=lambda pair:pair[0]['domain']!='telecom')
    if limit is not None:
        pending=pending[:limit]
    print('version',ver,'pending',len(pending),'reused',len(available),flush=True)
    errors=[]
    with ProcessPoolExecutor(max_workers=workers,mp_context=get_context('fork')) as pool:
        futures={pool.submit(run_one,line):m for m,line in pending}
        for i,f in enumerate(as_completed(futures),1):
            meta=futures[f]
            key=meta['row_id']
            try:
                result=f.result()
            except Exception as e:
                print('uncaught',key,repr(e)[:400],flush=True)
                errors.append(key)
                continue
            require(result['task']==meta['source_id'],'result join')
            item=dict(meta=meta,result=result)
            text=encode(item)
            if key in available:
                require(item==available[key],'nonreproducible '+key)
            with db:
                db.execute('insert or replace into runs values(?,?,?,?)',(ver,key,text,digest(text)))
            if i%25==0: print('saved',i,'of',len(pending),flush=True)
    done=completed(db,ver)
    require(not errors,'Replay failed '+str(errors))
    print('complete records',len(done),'missing',1344-len(done),flush=True)
    if limit is None:
        require(set(done)=={m['row_id'] for m,_ in cases},'coverage')
    db.close()

if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--workers',type=int,default=4)
    parser.add_argument('--limit',type=int)
    parser.add_argument('--rerun',action='store_true')
    parser.add_argument('--status',action='store_true')
    args=parser.parse_args()
    if args.status:
        status()
    elif not 1<=args.workers<=100 or args.limit is not None and args.limit<0:
        parser.error('invalid worker count or limit')
    else:
        main(args.workers,args.limit,args.rerun)
