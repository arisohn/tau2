"""Durable work queue. Decisions are supplied only by Codex, never generated here."""
import json, hashlib, sys, time, re, sqlite3
from pathlib import Path
ROOT=Path(__file__).resolve().parent
DB=ROOT/'work/review.sqlite'
def sha(s):
    return hashlib.sha256(s.encode()).hexdigest()
def connect():
    DB.parent.mkdir(exist_ok=True,parents=True)
    c=sqlite3.connect(DB,timeout=60,isolation_level=None)
    c.execute('pragma journal_mode=wal')
    c.execute('pragma synchronous=full')
    c.executescript('''
    create table if not exists jobs(id integer primary key, kind text, payload text, ids text, digest text unique,
        worker text, deadline integer, done integer default 0);
    create table if not exists labels(kind text,n integer,code text,note text,job integer,primary key(kind,n));
    create table if not exists log(event text, job integer, worker text, ts integer);
    create table if not exists forbidden(digest text, worker text, primary key(digest,worker));
    create table if not exists config(kind text primary key, version text);
    ''')
    return c
def version(kind):
    return sha((ROOT/f'prompts/{kind}_alignment.md').read_text()+(ROOT/'source.json').read_text()+(ROOT/'packets.py').read_text())
def verify(c,kind):
    if c.execute("select version from config where kind=?",(kind,)).fetchone()!=(version(kind),):
        raise ValueError("Mismatched source, packet code or prompt. Build fresh work queue.")
def register(kind,packets):
    c=connect()
    c.execute('begin immediate')
    c.execute('insert or ignore into config values(?,?)',(kind,version(kind)))
    verify(c,kind)
    for payload,ids in packets:
        ids=json.dumps(ids,separators=(',',':'))
        c.execute('insert or ignore into jobs(kind,payload,ids,digest) values(?,?,?,?)',(kind,payload,ids,sha(payload+ids)))
    c.commit()
def claim(c,w,only=None):
    now=int(time.time())
    c.execute('begin immediate')
    current=c.execute('select id,kind,payload from jobs where worker=? and done=0',(w,)).fetchone()
    if not current:
        current=c.execute('select id,kind,payload from jobs where done=0 and (worker is null or deadline<?) and (? is null or kind=?) and not exists (select 1 from forbidden f where f.digest=jobs.digest and f.worker=?) order by id limit 1',(now,only,only,w)).fetchone()
    if not current:
        c.commit()
        print('EMPTY')
        return
    i,kind,payload=current
    verify(c,kind)
    c.execute("update jobs set worker=?,deadline=? where id=?",(w,now+900,i))
    c.execute('insert into log values(?,?,?,?)',('claim',i,w,now))
    c.commit()
    print('JOB',i,kind)
    print(payload)
    print('END JOB',i)
def parse(kind,ids,lines):
    verdicts={}
    notes={}
    for line in lines:
        if not line.strip(): continue
        key,value=line.strip().split(None,1)
        if kind=='rl':
            code,note=value.split(None,1)
            n=int(key)
            if n in verdicts: raise ValueError(f"duplicate {n}")
            verdicts[n]=code
            notes[n]=note
        elif key in ids:
            if len(value)!=len(ids[key]): raise ValueError(f"{key} needs {len(ids[key])} labels for {ids[key]}, got {len(value)}")
            for n,code in zip(ids[key],value,strict=True):
                if n in verdicts: raise ValueError(f"duplicate {n}")
                verdicts[n]=code
        else:
            if int(key) in notes: raise ValueError('duplicate note')
            notes[int(key)]=value
    if set(verdicts)!=set(sum(ids.values(),[])): raise ValueError(f"wrong row set, expected {ids}")
    needed=set()
    for n,k in verdicts.items():
        if k not in ('P','X','M','U'): raise ValueError(f'bad label {n}')
        if k!='P' or kind=='rl': needed.add(n)
    if needed!=set(notes): raise ValueError(f"missing/extra observations {needed^set(notes)}")
    for n,v in notes.items():
        if not 3<=len(v)<=180 or v.startswith(('=','+','-','@')): raise ValueError(f"invalid observation {n}")
    return [(n,code,notes.get(n,'')) for n,code in verdicts.items()]
def save(c,w,i,lines):
    c.execute('begin immediate')
    row=c.execute('select kind,ids from jobs where id=? and worker=? and done=0',(i,w)).fetchone()
    if not row: raise ValueError('job unavailable, re-claim')
    kind,ids=row
    verify(c,kind)
    items=parse(kind,json.loads(ids),lines)
    c.executemany('insert into labels values(?,?,?,?,?)',[(kind,n,k,v,i) for n,k,v in items])
    c.execute('update jobs set done=1 where id=?',(i,))
    c.execute('insert into log values(?,?,?,?)',('save',i,w,int(time.time())))
    c.commit()
    print('SAVED',i,len(items))
def main():
    c=connect()
    cmd,*args=sys.argv[1:]
    if cmd=='status':
        print(c.execute('select kind,count(*),sum(done),sum(done=0 and worker is not null),sum(done=0 and worker is null) from jobs group by kind').fetchall())
        print(c.execute('select kind,code,count(*) from labels group by kind,code').fetchall())
    elif cmd=='claim': claim(c,*args)
    elif cmd in ('save','next'):
        save(c,args[0],int(args[1]),sys.stdin)
        if cmd=='next': claim(c,args[0],*args[2:])
    elif cmd=='release':
        c.execute('update jobs set worker=null,deadline=null where done=0 and worker=?',args[:1])
    else: raise ValueError(cmd)
if __name__=='__main__': main()
