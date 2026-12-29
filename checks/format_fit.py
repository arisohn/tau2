"""Direct use requires the native learning object for the intended algorithm."""
CODES={
    "E_NO_RL_TASK":"대화 이력과 답변만 있고 초기 환경·과제별 검증 명세가 없어 RL 과제로 직접 사용할 수 없음",
    "E_NO_SFT_TARGET":"시뮬레이터 과제 명세만 있고 대화 이력·지도 학습용 다음 답변이 없어 SFT에 직접 사용할 수 없음",
}

def check(row):
    if 'answer' in row and 'messages' in row:
        return ['E_NO_RL_TASK']
    if 'evaluation_criteria' in row and 'user_scenario' in row:
        return ['E_NO_SFT_TARGET']
    raise ValueError('Unexpected format for the pinned release')
