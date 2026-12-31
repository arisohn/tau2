# τ² SFT·RL 검수 V2

V2는 SFT 턴과 RL 과제에 각각 정책 전문과 도구 정의를 붙여 독립된 검수자 N명에게 배정한다. 기본값은 3명이다. V1과 달리 별도의 표본 재검토와 정책 재검토를 실행하지 않는다. V1의 코드·근거·고정 결과는 기존 경로에 보존했다. **모든 명령은 저장소 루트에서 Python 3.12로 실행한다.**

## 바로 확인하기

합성 예시에는 SFT 4턴, RL 2과제가 있다. 외부 데이터나 모델 없이 큐, 제출, 합의, 시뮬레이션 예시, 결과표와 ZIP의 연결을 확인할 수 있다. 예시의 판정과 시뮬레이션 결과는 테스트용이다.

```bash
python -m v2.audit --help
python -m v2.audit prepare --run-id demo --rounds 3 --fixture
python -m v2.audit demo --run-id demo
python -m v2.audit verify --run-id demo
python -m v2.audit replay --run-id demo
diff -qr work/v2/demo/results work/v2/demo/replayed
python -m unittest discover -s tests
```

기본 데모에서 1턴은 라벨 때문에 검수 전에 제외된다. 5행에 15건을 제출하고 SFT와 RL 각 1행이 최종 USE에 도달한다. `demo`는 fixture 이외의 실행에서 거부된다. `prepare`는 기존 실행을 덮어쓰지 않으므로 새로 시작하려면 새 ID를 사용한다.

## 실제 입력과 실행 환경

1. 고정 버전의 원본과 DB 9개를 준비한다. LFS를 지원하는 체크아웃에서는 아래 명령으로 원본과 선택적인 비교표만 내려받을 수 있다. 원본을 Hugging Face에서 받아야 한다면 `python source.py --fetch`가 source.json에 고정한 원본을 검증한 뒤 누락·불일치 파일을 내려받는다.
2. 표준 라이브러리로 큐·합의·리포트를 실행한다. 도구 스키마 추출과 실제 시뮬레이션은 별도 환경에서 고정된 의존성으로 실행한다. `V2_SIM_PYTHON`을 지정하지 않으면 `work/venv/bin/python`, 현재 Python 순으로 찾는다.

```bash
git lfs pull --include="data/**,results/audit.csv"
python source.py
python -m simulator.setup
python -m venv work/v2-env
export V2_SIM_PYTHON="$PWD/work/v2-env/bin/python"
"$V2_SIM_PYTHON" -m pip install -r simulator/requirements.txt
V2_LIVE_SIM=1 V2_SIM_WORKERS=3 python -m unittest discover -s tests
```

실제 시뮬레이터 통합 테스트는 고정 원본의 8과제로 동작한다. 기본 단위 테스트에서는 이 테스트만 건너뛴다. `work/tau2`의 런타임 파일은 simulator/upstream.json으로 검증한다. 다른 디렉터리에 같은 버전이 있으면 prepare와 simulate 양쪽에서 `--upstream 경로`를 지정할 수 있다.

## 실행과 검수자 연결

```bash
# 작은 실데이터 시험. 분할별 첫 두 행으로 제한
python -m v2.audit prepare --run-id pilot --rounds 3 --limit 2
# 전체 운영 실행. 검수 작업을 준비하며 모델 호출은 하지 않는다.
RUN=production-01
python -m v2.audit prepare --run-id "$RUN" --rounds 3
python -m v2.audit status --run-id "$RUN"
```

```text
source.json + 원본        Python 검사 35,513행
         |                       |
         +-- SFT 24,816턴 -------+-- RL 1,982과제
                         |
              전문 + 도구 + 행별 입력
                         |
              독립 N회 검수 (기본 80,394건)
                         |
             합의 + 정적 검사 + 중복 처리
                 /                 \
          SFT 후보                RL 후보
              |             기준 행동 / 무행동 / 대조
              +--------------------+
                         |
                 최종 검증 및 패키지
```

원본 리비전에서 metadata.correct와 metadata.reward가 모두 1인 SFT만 의미 검수한다. 나머지 8,715턴은 NOT_ELIGIBLE과 사유를 기록한다. RL은 1,982과제 전체를 의미 검수한다. 동시 작업 수와 행당 검수자 수는 독립적이다. 실제 사용 가능한 별도 세션을 N개 이상 준비한다. 100개 작업자 풀이라면 100개의 실제 세션을 등록하고 동일한 대기열에서 처리한다.

코디네이터는 작업자 세션을 열고 그 세션의 실제 식별자로 한 번씩 등록한다. 아래의 SESSION_ID는 해당 세션에서 확인한 값으로 설정한다. 등록 결과의 token은 해당 작업자에게만 전달한다. 작업자는 자신의 환경 변수 V2_WORKER_TOKEN으로 받은 후 [작업자 안내서](WORKER.md)를 따른다. 제출 JSON은 [공통 프롬프트](prompts/common.md), [SFT](prompts/sft.md), [RL](prompts/rl.md)에 맞춘다.

```bash
python -m v2.audit register --run-id "$RUN" --worker-id A001 --session-id "${SESSION_ID:?}"
# 아래부터 해당 검수자 세션에서 실행
python -m v2.audit claim --run-id "$RUN"
# 반환된 job_id 및 lease_id를 사용. answer.json은 직접 검수한 한 행의 결과
python -m v2.audit next --run-id "$RUN" --job-id "$JOB" --lease-id "$LEASE" < answer.json
```

검수자는 입력과 자신의 작업만 확인한다. 한 행의 N회 배정은 동일한 입력과 서로 다른 등록 세션을 요구한다. SQLite는 중복 ID와 중복 제출을 막고 토큰은 해시만 저장한다. 별도 세션의 실재 여부는 코디네이터가 확인한다. 같은 OS 권한으로 원본과 SQLite에 접근 가능한 작업자는 신뢰 경계 안에 있다. 격리가 필요하면 코디네이터가 CLI를 실행하고 출력 중 해당 검수 입력만 작업자에게 전달한다.

- `claim`은 진행 중인 작업을 다시 반환한다. 긴 작업은 `heartbeat`로 연장한다. 기본 임대는 900초이며 `prepare --lease-seconds`로 바꿀 수 있다. 중단된 작업은 `release` 또는 임대 만료 후 재배정한다. 새 임대를 받은 뒤에는 이전 임대 값으로 저장할 수 없다.
- `null`은 현재 세션이 가져올 작업이 없다는 의미다. 코디네이터는 `status`에서 done과 total이 같은지 확인한다. 남은 작업에 적합한 세션이 없으면 새 독립 세션을 등록한다.
- SFT 입력에는 원본 정책 블록과 대상 턴까지의 정보만 포함한다. 대화별로 같은 세션에 더 이른 턴을 나중에 보여주지 않는다. 정책 전문을 자르지 않는다. 입력이 설정된 기본 1 MiB를 넘으면 준비를 중지한다. 실제 검수자의 컨텍스트 한도를 고려해 `--max-packet-bytes`를 설정한다. 바이트 한도가 모델의 토큰 한도를 보장하지는 않는다.
- 원본 SFT에는 도구 스키마가 없어 양쪽 분할 모두 고정 τ²-bench에서 역할별 스키마를 읽는다. RL은 그 환경의 정책을 사용한다. 통신은 사용자 단말 도구와 기술 지원 매뉴얼을 포함한다. 원본 데이터 생성 당시 사용한 환경과 동일한지는 확인되지 않았다.

## 판정 확정과 재현

검수자가 직접 모든 작업을 제출한 뒤 다음 명령을 순서대로 실행한다. RUN에는 준비할 때 사용한 ID를 지정한다. 예시의 pilot도 별도 세션 검수와 아래 절차가 필요하다.

```bash
python -m v2.audit status --run-id "$RUN"
python -m v2.audit freeze --run-id "$RUN"
python -m v2.audit consensus --run-id "$RUN"
V2_SIM_WORKERS=2 python -m v2.audit simulate --run-id "$RUN"
python -m v2.audit finalize --run-id "$RUN"
python -m v2.audit export --run-id "$RUN"
python -m v2.audit verify --run-id "$RUN"
python -m v2.audit replay --run-id "$RUN"
diff -qr "work/v2/$RUN/results" "work/v2/$RUN/replayed"
```

- freeze는 행별 회차·작업자·세션·입력 해시와 제출 로그, 정책 인용을 확인하고 근거를 고정한다. 미제출이나 손상은 합의 HOLD와 구별해 처리를 중지한다. 리뷰 결과를 변경하려면 독립된 실행을 새로 만든다.
- 전원 P는 의미 PASS다. X가 절반을 넘으면 EXCLUDE, 나머지는 HOLD다. Python 검사와 결합할 때 제외가 보류보다 우선하고 경고는 유지한다. 다른 학습 목적에 해당하는 형식 오류는 해당 행의 판정을 바꾸지 않는다. 동일 입력·정답은 사용 가능성, 원본 순서에 따라 대표행을 고른다.
- RL 시뮬레이션 명세는 이번 실행에서 통과한 과제들로 만든다. 각 db_path에서 기준 행동과 무행동을 별도로 시작한다. 두 보상이 각각 1과 0이어야 하며 단언·행동·주문 품목·환불 합계·후속 예약 ID도 확인한다. 통신은 별도 사본에서 동기화 패치 전후를 비교하고 실제 로드된 평가기를 검증한다. V1과 달리 이관 외에 쓰기 동작, ACTION 기준에 해당하는 동작도 하나씩 생략한다. 생략 후 만점이면 보류한다. 의도적으로 동작을 뺀 대조군에서 후속 도구가 실패한 경우 해당 경고를 남긴다.
- 자연어 평가나 초기 대화 이력 등 현재 실행기가 처리할 수 없는 조건은 점수 없이 보류한다. 실행 환경 오류로 중단되면 원인을 해결한 뒤 simulate를 다시 실행한다. 런타임·DB·과제·패치가 같은 유효 체크포인트는 재사용한다. 기본 시뮬레이션 병렬도는 1이다.
- replay는 원본과 고정 근거에서 모델 호출 및 환경 재실행 없이 합의와 결과표를 재구성한다. 시뮬레이션 대상이 달라지면 새 실행 근거가 필요하다. verify는 동일한 계산을 수행해 기존 표와 배포한 ZIP이 있으면 해당 파일까지 비교한다. 기존 결과가 다르면 덮어쓰지 않는다.

## 결과 읽기

모든 경로는 `work/v2/<run_id>/` 아래에 있다. 운영 기록은 Git에 올리지 않는다. 별도 백업이 필요하면 실행 폴더와 사용한 코드 버전, 원본 리비전을 함께 보존한다. SQLite는 실행 중인 큐를 재개할 때 필요하며 검수 토큰은 백업하지 않는다.

| 경로 | 용도 |
|---|---|
| config.json, policies.json, static.jsonl | 버전과 실행 설정, 원문, 원본별 정적 검사와 입력 해시 |
| review.sqlite | 행별 작업, 임대, 검수자, 압축된 검수 입력 |
| evidence/ | 개별 판정 reviews.jsonl, 배정 로그 assignments.jsonl, 해시 명세 |
| simulation/ | 후보 명세, 실행 근거와 버전 |
| results/audit.csv | 원본 행별 검사, 합의, 최종 판정과 사유 |
| results/consensus.csv, disagreement.csv | 검수 대상 전체 및 등급이 갈린 행 |
| results/policy_violations.csv | 정책 관련 이슈가 제출된 검수별 근거. 위반 확정 건수와 다를 수 있다 |
| results/rl_validation.csv | 후보별 실제 보상과 진단, 패치 의존성 |
| results/use.csv, hold.csv, exclude.csv | 최종 상태별 원본 위치 |
| results/v1_v2_comparison.csv | V1 audit.csv 실파일이 준비 단계에 있었을 때만 생성하는 비교표 |
| results/summary.json, manifest.json | 분할·도메인별 통계, 결과 해시와 근거 연결 |
| export/, tau2-selected-v2.zip | 검증된 운영용 학습 데이터, 사용한 DB와 라이선스·패치 안내 |

일치율은 검수 대상 중 동일 등급에 전원 합의한 비율이다. 행별 agreement_ratio는 최빈 등급 수를 N으로 나눈 값이다. 선별률은 분할별 원본 수를 기준으로 한다. 일치율은 검수자의 판단이 같은 정도를 보여주며 정확도를 측정하려면 별도 정답 표본이 필요하다.

fixture와 sample은 각각 tau2-fixture-v2.zip, tau2-sample-v2.zip으로 구분하고 DO_NOT_TRAIN.txt를 넣는다. SFT는 source_id로 대화를 분리하고 answer에만 손실을 적용한다. RL은 원본 과제 내부와 DB를 보존한다. rl_rewards.csv는 대조용 기록이며 학습 보상은 학습 중에 실제 행동을 채점해 구한다.
