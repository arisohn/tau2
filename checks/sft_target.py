"""Observable assistant target and provenance. Hidden text cannot rescue an empty target."""
import re

CODES = {
    "E_TARGET_FORMAT": "학습 대상이 assistant가 아니거나 텍스트와 호출이 모두 비어 있음",
    "E_TARGET_META": "대화 식별자나 턴 번호가 없거나 시스템 도메인과 불일치",
    "R_TARGET_LEAK": "보이는 답변에 내부 추론 태그·보상 필드·평가 지시가 노출됨",
    "R_TARGET_REPEAT": "보이는 답변이 공백 정규화 후 직전 두 상담원 메시지와 동일함",
    "W_STRIP_REASONING": "thinking·reasoning을 입력 및 정답에서 제거하고 관찰 가능한 행동만 학습",
    "W_CLEAN_SYSTEM": "학습 전 시스템 문구에서 평가자 지시 또는 내적 추론 강제 문구 제거",
}

def domain(row):
    name=str(row['metadata']['source_dialog_id'])
    return 'telecom' if name.isdigit() else name.split('_')[0]

def check(row):
    a=row.get('answer') or {}
    if not isinstance(a,dict) or a.get('role')!='assistant' or not isinstance(a.get('content',''),str):
        return ['E_TARGET_FORMAT']
    text=a.get('content','').strip()
    found=[]
    if not text and not a.get('tool_calls'):
        found.append('E_TARGET_FORMAT')
    m=row.get('metadata') or {}
    history=row.get('messages') or []
    system=history[0].get('content','') if history else ''
    if not (m.get('source_dialog_id') and type(m.get('turn_index')) is int and m['turn_index']>=0
            and f'# {domain(row)} agent policy' in system.lower()):
        found.append('E_TARGET_META')
    if re.search(r'</?(?:think|thinking|reasoning)>|source_dialog_id|LLM JUDGE|evaluation_criteria',text,re.I):
        found.append('R_TARGET_LEAK')
    if len(text)>80:
        previous=[' '.join(msg.get('content','').split()) for msg in history if msg.get('role')=='assistant'][-2:]
        if previous==[' '.join(text.split())]*2:
            found.append('R_TARGET_REPEAT')
    if any('reasoning' in x or 'thinking' in x for x in [a,*history]):
        found.append('W_STRIP_REASONING')
    if 'LLM JUDGE' in system or '<think>' in system:
        found.append('W_CLEAN_SYSTEM')
    return found
