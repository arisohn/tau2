"""Only deduplicate identical observable input/target pairs within each split."""
from collections import defaultdict
from hashlib import sha256
import json

CODES={
    'E_DUPLICATE':'같은 입력과 정답의 중복본. 우선순위가 높은 대표 행만 유지',
    'W_MULTIPLE_TARGETS':'동일한 입력에 서로 다른 후속 응답이 있음. 대체 응답일 수 있음',
    'R_MULTIPLE_REWARDS':'같은 초기 조건·사용자 시나리오에 서로 다른 보상 명세가 연결됨',
}

def digest(x):
    return sha256(json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def observable(msg):
    calls=[]
    for raw in msg.get('tool_calls') or []:
        f=raw.get('function',raw)
        args=f.get('arguments')
        if isinstance(args,str):
            try: args=json.loads(args)
            except ValueError: pass
        calls.append([f.get('name'),args])
    return [msg.get('role'),msg.get('name'),msg.get('content') or '',calls]

def keys(split,row):
    if split=='sft':
        x=[observable(m) for m in row['messages']]
        y=observable(row['answer'])
    else:
        x=[row.get(k) for k in ('db_path','initial_state','user_scenario','ticket')]
        y=json.loads(row['evaluation_criteria'])
        for a in y.get('actions') or []:
            a.pop('action_id',None)
    return digest(x),digest(y)

def evaluate(rows):
    by_input=defaultdict(lambda:defaultdict(list))
    for r in rows:
        by_input[(r['split'],r['input_sha256'])][r['target_sha256']].append(r)
    for (kind,_),targets in by_input.items():
        for group in targets.values():
            best=min(group,key=lambda r:(r['priority'],r['line']))
            for r in group:
                r['duplicate_of']=best['row_id'] if best!=r else ''
                issues=[]
                if r['duplicate_of']:
                    issues.append('E_DUPLICATE')
                if len(targets)>1:
                    issues.append('W_MULTIPLE_TARGETS' if kind=='sft' else 'R_MULTIPLE_REWARDS')
                r['checks']['duplicates']=issues
