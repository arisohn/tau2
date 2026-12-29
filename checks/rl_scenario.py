"""Validate inputs for a simulator, independently of the reference outcomes."""
import re

CODES = {
    'E_SCENARIO_INPUT':'과제 ID·도메인·목표·사전 정보 또는 지시 누락',
    'E_SCENARIO_INIT':'통신 과제의 초기 상태나 사용자·상담원 환경 설정이 누락 또는 잘못됨',
    'R_SCENARIO_TICKET':'티켓에 평가 전용 필드명이 있어 정답 노출 여부 확인 필요',
}

def nonempty(x):
    return isinstance(x,str) and bool(x.strip())

def check(row):
    i=(row.get('user_scenario') or {}).get('instructions') or {}
    d=i.get('domain')
    if (d not in ('airline','retail','telecom') or not re.fullmatch(d+r'_\d+',row.get('id',''))
        or not all(nonempty(i.get(k)) for k in ['reason_for_call','known_info','task_instructions'])):
        return ['E_SCENARIO_INPUT']
    out=[]
    if d=='telecom':
        actions=(row.get('initial_state') or {}).get('initialization_actions')
        if (not isinstance(actions,list) or not actions or not nonempty(row.get('ticket'))
            or any(not isinstance(a,dict) or a.get('env_type') not in ('user','assistant')
                   or not nonempty(a.get('func_name')) or not isinstance(a.get('arguments'),dict)
                   for a in actions)):
            out.append('E_SCENARIO_INIT')
    if re.search('evaluation_criteria|reward_basis|env_assertions|action_id',row.get('ticket') or '',re.I):
        out.append('R_SCENARIO_TICKET')
    return out
