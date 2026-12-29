"""Bounded dynamic scheduling, single-writer atomic checkpoints. No row is sampled."""
from concurrent.futures import ProcessPoolExecutor, wait, FIRST_COMPLETED
from itertools import islice
import argparse
import hashlib
import json
import os
import sqlite3
import sys

from checks import (duplicates, format_fit, sft_target, sft_trace, sft_labels, sft_policy,
                    sft_tools, sft_observation, rl_scenario, rl_database, rl_reward, rl_feasibility)
from source import ROOT, EXPECTED, records, verify, fingerprint

MODULES={
    'sft':(format_fit,sft_target,sft_labels,sft_trace,sft_tools,sft_policy,sft_observation),
    'rl':(format_fit,rl_scenario,rl_reward,rl_database,rl_feasibility),
}
def code_fingerprint():
    paths=[ROOT/'source.json',ROOT/'source.py',ROOT/'scan.py',*sorted((ROOT/'checks').glob('*.py'))]
    return duplicates.digest([(p.name,fingerprint(p)) for p in paths])

def db(path=None):
    (ROOT/'work').mkdir(exist_ok=True)
    c=sqlite3.connect(path or ROOT/'work/static.sqlite',timeout=60)
    c.execute('pragma journal_mode=wal')
    c.execute('pragma synchronous=full')
    c.execute('''create table if not exists audited(
        version text, split text, n int, raw_hash text, result text, primary key(version,split,n))''')
    if 'record_sha' not in {x[1] for x in c.execute('pragma table_info(audited)')}:
        c.execute('alter table audited add column record_sha text')
    return c

def verified_cache(c, ver, split):
    for n,h,raw,checksum in c.execute(
        'select n,raw_hash,result,record_sha from audited where version=? and split=?',(ver,split)):
        if isinstance(raw,str) and hashlib.sha256(raw.encode()).hexdigest()==checksum:
            yield n,h

def unique_keys(pairs):
    fields=dict(pairs)
    if len(pairs)!=len(fields):
        raise ValueError('Duplicate keys in source row')
    return fields

def scan_row(entry):
    split,n,raw,raw_hash=entry
    r=json.loads(raw,object_pairs_hook=unique_keys)
    x,y=duplicates.keys(split,r)
    result=dict(row_id=f'{split}:{n:05d}',split=split,line=n,source_file=f'tau2_{split}_train.jsonl',
                row_sha256=raw_hash,input_sha256=x,target_sha256=y)
    if split=='sft':
        m=r['metadata']
        result.update(domain=sft_target.domain(r),source_id=m['source_dialog_id'],turn=m['turn_index'],
                      correct=m['correct'],reward=m['reward'],context_messages=len(r['messages']),
                      target_calls=len(r['answer'].get('tool_calls') or []))
    else:
        crit=json.loads(r['evaluation_criteria'])
        result.update(domain=r['user_scenario']['instructions']['domain'],source_id=r['id'],
                      db_path=r['db_path'],actions=len(crit.get('actions') or []))
    result['checks']={}
    for mod in MODULES[split]:
        codes=sorted(set(mod.check(r)))
        if not set(codes)<=set(mod.CODES):
            raise ValueError((mod,n,codes))
        result['checks'][mod.__name__.split('.')[-1]]=codes
    return split,n,raw_hash,json.dumps(result,ensure_ascii=False,separators=(',',':'))

def pending(c,ver):
    for split,count in EXPECTED.items():
        known=dict(verified_cache(c,ver,split))
        seen=0
        for n,raw in records(split):
            h=hashlib.sha256(raw).hexdigest()
            seen+=1
            if known.get(n)!=h:
                yield split,n,raw,h
        if seen!=count:
            raise ValueError((split,seen,count))

def process_batch(entries):
    return [scan_row(e) for e in entries]

def run(workers=4,batch=32,limit=None,path=None):
    if not 1<=workers<=100 or batch<1 or (limit is not None and limit<0):
        raise ValueError('invalid limits')
    verify()
    c=db(path)
    version=code_fingerprint()
    todo=islice(pending(c,version),limit)
    futures=set()
    done=0
    with ProcessPoolExecutor(max_workers=workers) as pool:
        while True:
            while len(futures)<workers*2:
                group=list(islice(todo,batch))
                if not group: break
                futures.add(pool.submit(process_batch,group))
            if not futures: break
            ready,futures=wait(futures,return_when=FIRST_COMPLETED)
            for f in ready:
                rows=f.result()
                with c:
                    c.executemany('insert or replace into audited values (?,?,?,?,?,?)',
                                  [(version,*r,hashlib.sha256(r[-1].encode()).hexdigest()) for r in rows])
                done+=len(rows)
                if done%2048 < len(rows):
                    print(f'saved {done}',flush=True)
    counts=dict(c.execute('select split,count(*) from audited where version=? group by split',(version,)))
    c.close()
    print('new',done,'saved',counts,'pending',sum(EXPECTED.values())-sum(counts.values()),flush=True)
    if limit is None and counts!=EXPECTED:
        raise ValueError('incomplete deterministic scan')
    return done

if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('--workers',type=int,default=min(4,os.cpu_count() or 1))
    cli.add_argument('--batch',type=int,default=32)
    cli.add_argument('--limit',type=int)
    args=cli.parse_args()
    run(**vars(args))
