"""Independent re-rating of all RL and a fixed ~1/32 of SFT packets."""
import sys
import review

def prepare():
    main=review.connect()
    review.DB=review.ROOT/'work/repeat.sqlite'
    if main.execute('select count(*) from labels').fetchone()[0]!=35513:
        raise ValueError('Finish all primary jobs first')
    aux=review.connect()
    aux.executemany('insert or ignore into forbidden values(?,?)',main.execute('select digest,worker from jobs'))
    aux.close()
    for kind in ('rl','sft'):
        review.verify(main,kind)
        review.register(kind,[(p,review.json.loads(ids)) for p,ids in main.execute(
            "select payload,ids from jobs where kind=? and (kind='rl' or substr(digest,1,2)<'08') order by id",(kind,))])
    main.close()

if __name__=='__main__':
    if sys.argv[1]=='prepare':
        prepare()
    else:
        review.DB=review.ROOT/'work/repeat.sqlite'
        review.main()
