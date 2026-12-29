from scan import *
alt=ROOT/'work/recheck.sqlite'
a=run(workers=2,batch=71,path=alt)
b=run(workers=2,batch=71,path=alt)
assert b==0
c1=db()
c2=db(alt)
def grab(c):
 return list(c.execute("select split,n,raw_hash,result from audited where version=? order by split,n",(code_fingerprint(),)))
first,second=map(grab,[c1,c2])
assert len(first)==35513 and first==second
print('2-worker 71 rows/batch equals 4-worker 32 rows/batch with resume at 137. Frozen rows compared',len(first))
