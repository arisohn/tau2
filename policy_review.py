"""Review specific ambiguous refund-method and data-cap claims with clarified policies."""
import json
import re
import sys
import review

def selected(domain, text, note):
    if domain=='retail':
        return bool(re.search(r'refund|exchange|payment',note,re.I) and
                    re.search(r'original|visa|mastercard|paypal|method|funded|paid.+card|card.+paid',note,re.I))
    if domain=='telecom':
        return bool(re.search(r'cycle|monthly|per month|each month|this month', text,re.I) and
                    re.search(r'2\s*GB|two gigabytes|refuel|top.up',text,re.I) and
                    re.search(r'limit|maximum|only|cannot|can.t|more data|additional data|allowed|another|already|unable|no more|per (billing|cycle|month)',text,re.I))
    return False

def pieces(c):
    notes=dict(c.execute("select n,note from labels where kind='sft'"))
    for payload,ids in c.execute("select payload,ids from jobs where kind='sft' order by id"):
        out=[]
        sel={}
        for block,(key,nums) in zip(payload.split('\n\n'),json.loads(ids).items(),strict=True):
            title,*lines=block.split('\n')
            if not title.startswith(key+' '): raise ValueError(title)
            domain=title.split()[1].split('_')[0]
            keep=[]
            context=[]
            for line in lines:
                m=re.match(r'^\[(\d+)\] ',line)
                if m:
                    n=int(m[1])
                    if selected(domain,line,notes[n]):
                        keep.append(n)
                    else:
                        line='A '+line[m.end():]
                context.append(line)
            if keep:
                sel[key]=keep
                out.append('\n'.join([title.split('targets=')[0]+'targets='+str(keep),*context]))
        if out:
            yield 'Apply prompts/policy_review.md '+review.sha((review.ROOT/'prompts/policy_review.md').read_text())+'\n'+'\n\n'.join(out),sel

def packets(c):
    parts=[]
    ids={}
    for payload,entries in pieces(c):
        if parts and len(payload)+sum(map(len,parts))>39000:
            yield '\n\n'.join(parts),ids
            parts=[];ids={}
        parts.append(payload)
        ids.update(entries)
    if parts:
        yield '\n\n'.join(parts),ids

if __name__=='__main__':
    if sys.argv[1]=='prepare':
        c=review.connect()
        items=list(packets(c))
        print('focused jobs',len(items),'targets',sum(len(x) for _,ids in items for x in ids.values()))
        review.DB=review.ROOT/'work/policy.sqlite'
        review.register('sft',items)
    else:
        review.DB=review.ROOT/'work/policy.sqlite'
        review.main()
