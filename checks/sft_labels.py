"""Strict positive demonstration policy. Both source fields are required."""
CODES = {
    "E_LABEL_SCHEMA": "correct 또는 reward가 0이나 1이 아님",
    "E_LABEL_NEGATIVE": "원본 correct와 reward가 모두 0이라 양성 시연에서 제외",
    "E_LABEL_CONFLICT": "원본 correct와 reward가 불일치해 양성 시연에서 제외",
}


def check(row):
    m=row.get('metadata') or {}
    a,b=m.get('correct'),m.get('reward')
    if any(type(v) not in (int,float) or v not in (0,1) for v in (a,b)):
        return ['E_LABEL_SCHEMA']
    if a!=b:
        return ['E_LABEL_CONFLICT']
    return [] if a else ['E_LABEL_NEGATIVE']
