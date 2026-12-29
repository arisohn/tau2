import json,collections as c,hashlib
C=c.Counter();D=c.defaultdict(list);T=c.Counter();U=c.Counter(); A=c.Counter()
for idx,s in enumerate(open('data/tau2_sft_train.jsonl'),1):
 r=json.loads(s)
 m=r['metadata'];a=r['answer'];d=m['source_dialog_id'].split('_')[0];d=d if d in ['airline','retail'] else 'telecom'
 C[d,m['correct'],m['reward'],bool(a.get('content')),bool(a.get('tool_calls'))]+=1
 D[d,m['source_dialog_id']].append((idx,m['turn_index'],len(r['messages']),r['messages'],a,m))
 T[d,m['correct'],m['reward']]+=1;U[d,tuple(a)]+=1
 H=r['messages']; A[d,len(H),hashlib.md5(str(H).encode()).digest()]+=1
print(C,len(D),T,U,len(A))
K=c.Counter();sums=c.Counter()
for (d,i),L in D.items():
 L.sort(key=lambda x:x[2])
 K[d,len(set(k[1] for k in L))==len(L),len(set(k[2] for k in L))==len(L),all(k[3]==L[-1][3][:k[2]] for k in L)]+=1
 if all((k[5]['correct']==k[5]['reward']==1) for k in L):
  sums[d,'n']+=1;sums[d,'rows']+=len(L)
  for r in L[-1][3][1:]+[L[-1][4]]:
   sums[d,r['role']]+=len(r.get('content') or '')+len(str(r.get('tool_calls') or ''))
print(K,sums)
for d in ['airline','retail','telecom']:
 r=next(l for (dom,i),l in D.items() if dom==d)
 print(d,[(k[0],k[1],k[2]) for k in r])
 open('work/'+d+'.txt','w').write(r[0][3][0]['content'])
