"""Transparent, conservative, deterministic fusion of Python and Codex checks."""
from collections import Counter
import json
from checks import duplicates, format_fit
import scan
from evidence import PROMPTS, POLICY, require

CODES={
 'E_CODEX_X':'관찰 근거와 명백히 모순되는 답변 또는 보상 조건',
 'R_CODEX_M':'요청 누락, 권한 또는 정책 위반 소지',
 'R_CODEX_U':'근거가 불충분하거나 시나리오·행동 대응이 불명확',
 'R_CODEX_DISAGREE':'독립 검토의 4단계 등급이 서로 달라 사용 보류',
}

def grade(codes):
    if any(c.startswith('E_') for c in codes):
        return 'EXCLUDE'
    if any(c.startswith('R_') for c in codes):
        return 'HOLD'
    return 'USE'

def semantic(first,second='',policy=''):
    if policy:
        return policy
    if second and second!=first:
        return 'DISAGREE'
    return first

def findings(r):
    return sorted(code for name,codes in r['checks'].items() if name!='format_fit' for code in codes)

def fuse(rows,labels):
    for r in rows:
        split=r['split']
        k=split,r['line']
        primary=labels['primary'][k]
        repeat=labels['repeat'].get(k,{})
        policy=labels['policy'].get(k,{})
        require(split!='rl' or repeat,'missing second RL review')
        prompts=[PROMPTS[split]]
        if policy:
            prompts.append(POLICY)
        for phase,review in [('primary',primary),('repeat',repeat),('policy',policy)]:
            r[phase+'_code']=review.get('code','')
            r[phase+'_note']=review.get('note','')
            r[phase+'_job']=review.get('job','')
        r['codex']=semantic(r['primary_code'],r['repeat_code'],r['policy_code'])
        r['checks']['codex']={'P':[],'M':['R_CODEX_M'],'U':['R_CODEX_U'],'X':['E_CODEX_X'],
                              'DISAGREE':['R_CODEX_DISAGREE']}[r['codex']]
        r['priority']=['USE','HOLD','EXCLUDE'].index(grade(findings(r)))
        r['prompt_files']='|'.join(prompts)
    duplicates.evaluate(rows)
    for r in rows:
        split=r['split']
        codes=findings(r)
        r['decision']=grade(codes)
        r['reasons']='|'.join(c for c in codes if not c.startswith('W_')) or 'PASS'
        r['warnings']='|'.join(c for c in codes if c.startswith('W_'))
        for mode in ('sft','rl'):
            native=mode==split
            r[mode+'_decision']=r['decision'] if native else 'INCOMPATIBLE'
            r[mode+'_use']=int(r[mode+'_decision']=='USE')
            r[mode+'_reason']=r['reasons'] if native else '|'.join(r['checks']['format_fit'])
        r['python_files']='|'.join('checks/'+name+'.py' for name in r['checks'] if name!='codex')+'|decision.py'
        for key,values in r['checks'].items():
            r['check_'+key]='|'.join(values) or 'PASS'
    return rows

def catalog():
    out={}
    for split,modules in scan.MODULES.items():
        for mod in [*modules,duplicates]:
            for k,v in mod.CODES.items():
                out[k]=dict(code=k,meaning_ko=v,file=mod.__name__.replace('.','/')+'.py')
    for k,v in CODES.items():
        out[k]=dict(code=k,meaning_ko=v,file='decision.py')
    return out

def summary(rows,labels):
    result={'total':len(rows),'uninspected':0,'splits':{},'domains':{},'agreement':{}}
    for kind in scan.MODULES:
        group=[r for r in rows if r['split']==kind]
        result['splits'][kind]=dict(Counter(r['decision'] for r in group))
        result['domains'][kind]={domain:dict(Counter(r['decision'] for r in group if r['domain']==domain))
                                 for domain in ('airline','retail','telecom')}
        paired=[r for r in group if r['repeat_code']]
        matrix=Counter(r['primary_code']+'_'+r['repeat_code'] for r in paired)
        exact=sum(r['primary_code']==r['repeat_code'] for r in paired)
        binary=sum((r['primary_code']=='P')==(r['repeat_code']=='P') for r in paired)
        result['agreement'][kind]=dict(n=len(paired),exact=exact,pass_agreement=binary,confusion=dict(matrix))
    result['codex']={s:{k:dict(Counter(v['code'] for (split,_),v in group.items() if split==k))
                        for k in scan.MODULES} for s,group in labels.items()}
    result['workers']=len(set(r['worker'] for r in labels['primary'].values()))
    result['jobs']={stage:len(set(r['job'] for r in group.values())) for stage,group in labels.items()}
    result['reviewed']={s:len(v) for s,v in labels.items()}
    result['policy_changes']=sum(bool(r['policy_code']) and r['policy_code']!=r['primary_code'] for r in rows)
    result['findings']=dict(Counter(c for r in rows for c in findings(r)))
    result['admitted_dialogs']=len({r['source_id'] for r in rows if r['sft_use']})
    result['dialogs']=len({r['source_id'] for r in rows if r['split']=='sft'})
    return result
