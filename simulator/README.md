# τ²-bench 보상 검증 프로토콜

## 실행 범위와 질문

대상은 [이전 완료본의 검증 정보](previous.json)와 대조해 고정한 [RL 사용 후보 1,344행](../evidence/rl_candidates.csv)이다. 동일한 과제와 동일한 초기 상태에서 어떤 행동을 실행했는지에 따라 보상이 달라지는지 측정한다. 항공 740행, 소매 350행, 통신 254행이다. 이전에 보류·제외한 RL 638행과 SFT 33,531행은 이번 시뮬레이션 적용 대상에서 제외했다.

시뮬레이터는 [Sierra Research의 τ²-bench v0.2.0 소스](https://github.com/sierra-research/tau2-bench/tree/f8de30c298689cbe0117d76a378e7315a17e5bd8)다. 데이터셋 공개 당시 이용할 수 있었던 공식 τ² 릴리스를 선택했다. 배포자의 학습 환경과 정확히 동일한 커밋인지는 확인되지 않았다. 다른 구현이나 새 릴리스에서 결과가 달라질 수 있다. 공개 소스의 버전 문자열은 0.2.1-dev이며 실제 고정 기준은 아래 커밋이다.

```text
f8de30c298689cbe0117d76a378e7315a17e5bd8
```

## 통신 DB 불일치의 원인과 수정

공식 소스와 [수정 한 줄](telecom_sync.patch)을 구분해 보관한다. [초기 판정표의 해시](pre_sync.json)와 [통신 254행의 직전 판정](../evidence/pre_sync.csv)에서 R_SIM_SYNC로 보류됐던 136행을 고정했다. 최종 결과표에는 통신 254개에 한해 수정된 평가기의 점수를 쓴다. 항공·소매는 이번 수정 범위 밖이다.

1. [수행한 행동 경로](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/environment/environment.py#L320-L335)에서 set_state는 도구 호출을 get_response로 재생한다. [호출 구현](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/environment/environment.py#L390-L404)은 make_tool_call 성공 직후 sync_tools를 호출한다.
2. [채점기 기준 행동 경로](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/evaluator/evaluator_env.py#L86-L120)는 기준 환경을 따로 만들고 make_tool_call을 직접 호출한다. 해당 함수는 동기화를 생략한다. 두 환경의 통신사 DB는 같아도 단말 상태가 다르면 DB 비교가 실패한다.
3. [통신 동기화 함수](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/domains/telecom/environment.py#L40-L94)는 회선과 요금제를 읽어 사용자 단말의 상태를 갱신한다. 데이터 충전 후 한도 초과 표시가 true로 남은 96건, 로밍 활성화 후 허용 표시가 false로 남은 84건이 확인됐다. 두 문제가 함께 나타난 44건을 한 번만 세면 136개다.
4. 기준 행동이 성공할 때마다 같은 기준 환경에서 동기화를 한 번 호출한다. [공식 통신 과제 관리 코드](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/domains/telecom/tasks/manager.py#L213-L222)도 이 순서를 쓴다. 여러 호출이 이어지는 동안 결제 요청·회선 상태처럼 다음 동작에 필요한 값이 제때 갱신돼야 한다. 실제로 대조군 중 telecom_203에서는 결제, 회선 재개, 재부팅이 이어져 마지막의 일괄 동기화만으로는 불일치가 해소되지 않았다.
5. 원래 보상 기준과 결합식은 유지한다. 136개에는 기본 DB와 COMMUNICATE가 적용된다. 단말 DB 비교를 생략하거나 예측 환경과 기준 환경 사이에서 상태를 복사하지 않는다. 기준 환경에는 정답 행동만 입력한다. 통신 외의 두 도메인은 기본 빈 sync_tools 구현을 상속한다.

### 실행 증거

* [비교 실행기](sync_run.py)는 work/tau2 원본을 유지하고 파일별 해시를 확인한 별도 work/tau2-sync 사본에 [수정 도구](apply_sync.py)를 적용한다. 이어서 독립 프로세스마다 원본과 수정본의 EnvironmentEvaluator를 순차 사용한다. 별도 프로파일러는 공식 채점기가 DB 해시를 조회하는 순간에만 값을 관측한다. 진단을 위해 원본 실행이 끝난 뒤 호출하는 sync_tools와 분리했다. 전체 단말 정보 대신 두 DB 해시와 달랐던 필드 이름, 불리언 차이만 저장한다.
* [수정 전후 근거](../evidence/sync_runs.jsonl)는 원본 행, 보상 명세 해시, 기준·무행동 양쪽의 응답 해시, 보상 요소, DB 비교, 특정 행동을 뺀 대조 실행을 포함한다. 254개에 두 환경과 두 조건을 적용해 총 1,016회 실행했다. 수정본에서는 기준 행동에서 데이터 충전만 뺀 96회, 로밍 활성화만 뺀 84회, 이관만 뺀 13회를 추가로 확인했다. 193회 모두 0점이었다.
* [독립 설치 검증](sync_verify.py)은 깨끗한 별도 프로세스에서 수정된 모듈을 일반적인 방식으로 가져온다. 프로파일러와 평가기 전환 없이 254개를 각 두 조건으로 다시 실행한다. 508회 결과가 [비교 실행과 동일](../evidence/sync_installed.json)해야 한다. 이러한 실행 수는 동일 절차의 재현성 시험을 반복한 횟수를 제외한다.
* [검증 코드](sync_checks.py)는 원본과 기존 근거의 일치, 보상 기준 보존, 실행 측 DB와 응답의 동일성, 보상과 모든 대조군 결과를 확인한다. [136행 비교표](../results/telecom_sync.csv)의 pre_sync_ 열은 수정 전 값이며 현재 점수와 사용 여부는 reference_reward, noop_reward, rl_use다. 나머지 통신 118개는 [전체 검증표](../results/rl_validation.csv)에서 sync_role이 CONTROL이다.
* [학습용 설치 절차](../dataset_info/NOTICE.md)를 따르고 수정본이 실제로 로드되도록 한다. 학습용 ZIP에는 원본 과제, DB, 패치, 설치 도구와 검증 색인이 있다. 적용 전후의 소스 해시가 다른 버전에는 자동으로 적용되지 않는다. 고정한 공식 버전에 대한 로컬 변경이다.

## 실제 실행 방식

1. 원본 JSONL의 줄 번호·행 해시·과제 ID·도메인·DB 경로를 대조한다. 문자열 형태의 evaluation_criteria만 JSON으로 해석하고 [공식 Task](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/data_model/tasks.py)를 생성한다. 초기 상태·호출 주체·행동 인자·단언·명시적 보상 기준은 원본 그대로다. 보상 기준이 없으면 이 버전의 기본값인 DB와 COMMUNICATE를 적용한다. 모든 대상에서 전달 정보와 자연어 단언은 비어 있다.
2. [공식 Orchestrator](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/orchestrator/orchestrator.py)가 두 역할의 메시지를 전달한다. 모델의 자유 대화 대신 결정적인 스크립트가 발화 차례와 함수 호출을 정한다. 시드 42, 최대 200스텝, 양측 참여 모드다. 도구 응답은 시뮬레이터가 실제로 생성한다. 언어 모델 호출은 없다.
3. **기준 실행**에서 원본 actions 순서대로 상담원과 사용자의 도구를 한 번에 한 개씩 실행한다. 원래 행동 ID, 이름, 인자, 호출 주체, 결과 ID까지 일치해야 한다. **무행동 실행**에서는 초기화만 동일하게 수행하고 양측 모두 과제 행동을 실행하지 않는다. 양쪽 모두 사용자 종료 메시지로 정상 종료해야 한다.
4. 매 실행에서 해당 행의 db_path를 공식 환경 생성자에 전달한다. 파일을 파싱한 원자료만 프로세스별로 캐시하고, 실행 환경과 채점용 예측·기준 환경은 각각 새로 생성한다. 통신 단말의 초기 DB는 공식 user_db.toml을 쓴다. 별도로 9개 스냅샷과 보상 기준 조합 11개에서 캐시 없는 공식 DB.load 경로로 재실행해 두 조건의 실행 결과 및 도구 응답 해시를 대조한다.
5. 공식 [evaluate_simulation](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/evaluator/evaluator.py)의 EvaluationType.ALL로 채점한다. 채점하는 동안에는 공식 DB 비교·행동 비교·상태 단언·보상 결합 방식을 그대로 유지한다. 무행동 조건에도 동일한 기준 행동과 보상 명세를 준다. 양쪽 모두 실제 시뮬레이터가 계산한 reward와 구성 요소를 보존한다.
6. 평가기 내부에서 기준 행동 예외가 경고로만 기록될 수 있으므로 도구의 오류 표시와 평가기 경고를 별도로 수집한다. 실행 결과가 누락되거나 불완전하면 완료 파일을 새로 만들지 않는다. 결과표의 호출 수는 기준 궤적의 도구 수이며 초기화와 내부 채점 재생은 세지 않는다.

## 판정

| 확인 사항 | 적용 방식 |
|---|---|
| 기준 보상 1, 무행동 보상 0 | 두 조건을 만족하면 reward_pair_pass가 1이다. 아래 추가 검사도 통과해야 최종 사용한다. |
| 무행동 보상 1 | E_SIM_NOOP로 제외한다. |
| 기준 보상 0 | 원칙적으로 E_SIM_REFERENCE로 제외한다. 아래 동기화 차이가 확인되면 R_SIM_SYNC로 보류한다. |
| 실행 도구 오류, 내부 기준 행동 오류, 실패한 상태 단언·행동 확인 | 항목별 R_SIM 코드로 보류한다. |
| 상담원 이관 생략 시에도 만점 | R_SIM_HANDOFF로 보류한다. 사용자가 이관을 반드시 원했다는 추론은 하지 않는다. 이관을 보상에 반영할 필요가 있는지 점검하기 위한 보수적인 선별 규칙이다. |
| 주문 변경 결과 불일치 또는 취소 후 순결제액 음수 | 각각 R_SIM_RETAIL_VARIANT 또는 R_SIM_RETAIL_OVERREFUND로 보류한다. |
| 평가에는 표시되지만 합산에서 빠진 요소 | W_SIM 경고로 명시한다. 명시적 ENV_ASSERTION 기준에서는 DB 불일치 자체가 실패 사유가 되지 않는다. |

최종 기준은 원본 보상과 추가 품질 검사다. 점수 하나만으로 판정하지 않는다. 기존 제외 우선, 이후 보류, 나머지 사용 원칙을 따른다. 최종 학습용 RL은 원본 행의 바이트를 유지한다.

## 추가 진단

* **동기화** — [환경 평가기](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/evaluator/evaluator_env.py)는 예측 궤적을 메시지로 재생하고, 기준 환경에서는 make_tool_call을 직접 실행한다. [환경 구현](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/environment/environment.py)에서 직접 호출은 상태 동기화를 수행하지 않는다. 통신 분야에서는 상담원 DB와 단말 DB가 모두 비교 대상이다. 채점이 끝난 뒤 별도 측정으로 기준 환경에 sync_tools를 한 번 호출해 두 DB가 모두 일치하는지 확인한다. 보상은 변경하지 않는다.
* **통신 보상 기준** — 상태 단언이 있지만 보상 기준이 생략된 통신 195행만 별도 사본에서 ENV_ASSERTION으로 설정하고 기준 행동과 무행동을 모두 재실행한다. 실행 오류, 호출·응답 해시, 단언 결과와 DB 비교 결과가 원래 조건과 같은지 대조한다. 점수 차이는 보상 기준 선택에 대한 민감도다. 이 점수는 원래 실패를 통과로 바꾸는 데 사용하지 않는다.
* **이관** — 이관이 있는 28행을 모두 다시 실행한다. 보상 기준과 정답은 유지하고 실행할 행동에서 transfer_to_human_agents만 뺀다. 남은 호출 결과가 같은지 해시로 대조한다. DB 중심 보상은 같은 최종 상태를 만드는 다른 행동 경로도 허용하므로 이관 누락을 구분할 수 없는 경우가 있다.
* **소매** — [소매 도구](https://github.com/sierra-research/tau2-bench/blob/f8de30c298689cbe0117d76a378e7315a17e5bd8/src/tau2/domains/retail/tools.py)가 양쪽에서 똑같은 오류를 내면 DB 비교는 통과할 수 있다. 상품 변경 도구의 주문 결과를 독립적으로 카탈로그와 대조하고, 주문 취소 전후 결제·환불 총액을 센트 단위로 검산한다. 본 검사는 상품 변경과 취소의 두 가지 알려진 오류 유형을 다룬다.

## 실행과 재개

프로젝트 루트에서 Linux와 Python 3.12를 사용한다. 원본 입력은 source.py가 고정한다. 처음 실행할 때만 다운로드가 필요하다. 전체 감사 결과 재생에는 별도 환경이 필요 없으며, 아래 명령은 시뮬레이션을 새로 실행할 때 쓴다. 이름이 같은 별개 프로젝트인 PyPI tau2 패키지는 사용하지 않는다.

```bash
python source.py --fetch
python -m simulator.setup
python -m venv work/venv
work/venv/bin/python -m pip install -r simulator/requirements.txt
work/venv/bin/python -m simulator.run --workers 4
work/venv/bin/python -m simulator.crosscheck
work/venv/bin/python -m simulator.telecom
work/venv/bin/python -m simulator.transfer
work/venv/bin/python -m simulator.sync_run --workers 4
work/venv/bin/python -m simulator.sync_verify
python -m simulator.sync_checks
python -m simulator.rewards
python audit.py replay
python audit.py verify
python export_selected.py
python package_selected.py
```

* [설치 코드](setup.py)는 공식 커밋의 압축 파일에서 [검증 목록](upstream.json)에 있는 소스와 데이터만 추출해 SHA-256을 확인한다. 새 실행에 사용한 패키지는 [버전 목록](requirements.txt)으로 고정했다.
* [실행기](run.py)는 4개 프로세스에 작업을 동적으로 분배한다. 기준·무행동 한 쌍을 완료하는 즉시 SQLite에 커밋한다. 진행 현황은 `python -m simulator.run --status`로 조회한다. 중단 후 같은 명령을 실행하면 누락된 과제 또는 체크섬이 맞지 않는 과제를 재실행한다. --limit 10은 부분 실행, --rerun은 기존 결과와 전 항목 대조용이다. 한 번에 실행기 하나만 실행한다.
* 통신 수정만 재검증하려면 고정본의 evidence를 보존한다. 원본과 work/venv 준비 후 simulator.sync_run부터 실행한다. 진행 상황은 `python -m simulator.sync_run --status`로 확인한다. work/sync.sqlite에 수정 전후 조건과 생략 실험까지 끝난 과제마다 저장한다. 같은 명령을 다시 쓰면 동일 버전의 유효한 기록만 건너뛴다. 전수 재실행과 저장본 대조에는 --rerun을 붙인다. 기존 1,344개 원본 실행을 보관한 work/rewards.sqlite가 없는 경우 simulator.rewards 단계는 건너뛰고 동봉된 원본 실행 기록을 유지한다. 수정 실행이 기존과 다르면 검증이 중단된다.
* [결과 고정 코드](rewards.py)는 1,344행 전체와 추가 진단이 모두 있어야 성공한다. 기존 판정 또는 입력이 바뀌어 대상 집합이 달라지면 기존 결과와 자동 결합하지 않는다. work와 evidence를 포함한 실행 중 디렉터리를 유지한다.
* [실행 근거](../evidence/rl_runs.jsonl)에는 행 식별자, 호출 수, 도구 반환값 해시, 오류, 판정 요소, 최종 보상을 기록한다. 소매 재검사용으로 필요한 주문 항목·결제 내역만 추가한다. [통신 진단](../evidence/telecom_probe.jsonl), [이관 진단](../evidence/transfer_probe.jsonl), [캐시 없는 대조](../evidence/uncached.json)는 별도 파일에 있다. 시간과 매회 임의로 생성되는 대화 UUID는 비교에서 제외한다.

이 시험은 해당 버전의 보상 신호가 정해진 입력을 구분하는지 측정한다. 훈련 모델의 성공률, 새로운 대화 방식에 대한 정책 준수, 모든 가능한 잘못된 행동의 차단, 실제 훈련 효과를 보증하지 않는다.
