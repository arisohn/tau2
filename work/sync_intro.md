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

