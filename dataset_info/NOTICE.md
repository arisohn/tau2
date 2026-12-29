# AReaL-tau2-data 선별본

원저작자 inclusionAI · [원본 스냅샷](https://huggingface.co/datasets/inclusionAI/AReaL-tau2-data/tree/86971dc03da6e7c1a7933295e05b84aab8215386) · [Apache License 2.0](LICENSE)

이 사본은 위 원본의 일부를 선별해 수정한 평가 산출물이다. 원본 배포자의 공식 분할과 수량이 다르다. 원본 카드와 출처는 [original_card.md](original_card.md)를 참조한다.

## 통신 136개 과제의 필수 실행 조건

**학습에 사용할 τ²-bench 평가기에 동기화 수정을 먼저 적용한다.** 통신 254개 중 rl_rewards.csv에서 `sync_patch_required=1`인 136개는 수정 전 기준 행동도 0점이다. 과제와 DB 파일만으로는 이 채점 오류를 고칠 수 없다. 나머지 통신 118개는 수정 전후에 동일한 보상을 받았다.

공식 Sierra Research 소스의 별도 사본에서 아래 커밋을 사용한다. 아래 명령은 압축을 푼 선별본 디렉터리에서 실행한다. 스크립트는 지정된 사본의 evaluator_env.py만 수정하고 해시가 다른 파일을 거부한다. telecom_sync.patch는 동일 변경을 보여 주는 참고용 파일이다.

```bash
git clone https://github.com/sierra-research/tau2-bench.git tau2-training
git -C tau2-training checkout --detach f8de30c298689cbe0117d76a378e7315a17e5bd8
python apply_sync.py tau2-training
python apply_sync.py tau2-training --check
export PYTHONPATH="$PWD/tau2-training/src${PYTHONPATH:+:$PYTHONPATH}"
export TAU2_DATA_DIR="$PWD/tau2-training/data"
```

시뮬레이터 의존성을 설치한 환경에서 학습 작업자도 이 소스 경로를 사용하도록 한다. 이미 실행 중인 프로세스는 다시 시작한다. 각 과제의 db_path에 지정된 DB를 **실행 환경과 채점 환경 양쪽**의 생성자에 전달한다. 수정본은 채점기의 기준 행동 직후에 sync_tools()를 호출한다. DB 비교, 원본 reward_basis, 보상 합산과 정답 행동은 유지한다. 이 수정은 이 데이터의 검증용 로컬 변경이다.

## 파일 구성

* sft.jsonl은 사용 후보만 원본 순서대로 뽑았다. 원본에 대응하는 row_id를 추가하고 messages와 answer에서 thinking·reasoning을 제거했다. 시스템의 평가자 지시와 추론 강제 문구를 제거했다. metadata를 제외했다. messages는 조건으로만 사용하고 answer에만 손실을 적용한다. 사용자 기기 호출과 상담원 호출의 역할, 병렬 도구 결과 순서를 보존한다. 대화별 분할 키는 use.csv의 source_id다.
* rl.jsonl은 사용 후보 과제의 원본 JSONL 행만 모았다. 행 내부와 DB 스냅샷 9개는 수정하지 않았다. 데이터 압축을 푼 디렉터리를 기준으로 db_path를 해석한다. 과제의 평가 명세는 환경에서만 사용한다. 아래 동기화 수정을 통신에 적용한 검증에서 모든 수록 과제가 기준 행동 1점과 무행동 0점을 받았고 추가 품질 검사도 통과했다. 모델의 자유 대화 성공률이나 다른 버전의 보상은 보장하지 않는다.
* use.csv는 원본 줄 번호와 대화 또는 과제 ID를 제공한다. 선별 파일별 행 순서는 use.csv에서 해당 분할의 사용 플래그가 1인 레코드 순서와 같다. source.json의 해시는 선별 전 원본에 적용된다.
* rl_rewards.csv는 rl.jsonl과 같은 순서로 정리한 검증 기록이다. 기준 행동과 무행동의 보상, 채점 기준, 경고, 원본 및 실행 근거 해시가 있다. 모델의 입력이나 고정 학습 보상으로 쓰지 않는다. 실제 RL 보상은 모델이 수행한 행동을 환경에서 채점해 구한다.

Modified subset of inclusionAI/AReaL-tau2-data. SFT demonstrations were filtered, keyed, stripped of reasoning and metadata, and system instructions were edited. RL tasks were filtered without modifying individual records. Database snapshots are unchanged.
