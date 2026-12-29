# AReaL-tau2-data 전수 평가

원본 35,513행의 SFT 및 RL 직접 사용 적합성을 판정한 Python 3.12 프로젝트다. 저장된 결과 재생은 표준 라이브러리와 다운로드용 curl만 필요하다. 실제 τ²-bench 재실행은 별도 가상환경을 사용한다. 원본은 [Hugging Face의 고정 리비전](https://huggingface.co/datasets/inclusionAI/AReaL-tau2-data/tree/86971dc03da6e7c1a7933295e05b84aab8215386)에서 받는다. 다른 세션의 평가 결과를 가져오지 않았다.

| 먼저 볼 파일 | 용도 |
|---|---|
| [REPORT.md](REPORT.md) | 결과 요약, 도메인 차이, 사례와 한계 |
| [PLAN.md](PLAN.md) | 기준, 판정 규칙, 항목별 Python·Codex 프롬프트 |
| [results/telecom_sync.csv](results/telecom_sync.csv) | 보류됐던 통신 136행의 수정 전후 보상과 추가 검증 결과 |
| [dataset_info/NOTICE.md](dataset_info/NOTICE.md) | 통신 학습용 평가기 패치 적용과 확인 |
| [results/rl_validation.csv](results/rl_validation.csv) | 이전 RL 사용 후보 1,344행의 보상·대조 실험·최종 사용 판정 |
| [simulator/README.md](simulator/README.md) | 실제 τ²-bench 실행 방법, 버전, 진단 기준과 한계 |
| [results/audit.csv](results/audit.csv) | 모든 원본 행에 대응하는 판정과 근거 |
| [results/use.csv](results/use.csv) | 사용 플래그가 1인 20,398행의 원본 위치 |
| [results/codes.csv](results/codes.csv) | 오류·보류·경고별 한국어 설명과 발생 수 |
| [results/summary.json](results/summary.json) | 도메인별 통계, 독립 판정 일치도와 교차표 |
| [results/COMPLETE.json](results/COMPLETE.json) | 완료 조건, 버전과 출력 파일 해시 |
| [evidence/manifest.json](evidence/manifest.json) | 저장한 Codex 판정과 입력 생성 코드의 버전 |

## 표 읽기

* `row_id`는 분할과 1부터 센 원본 줄 번호로 만든 키다. 예를 들어 `sft:00001`은 SFT 파일의 첫 번째 행이다. `source_id`는 SFT 대화 ID 또는 RL 과제 ID이고 `turn`은 원본의 턴 번호다. 행 번호와 턴 번호를 혼동하지 않는다.
* `sft_use`와 `rl_use`가 각각 1인 행만 해당 용도의 사용 후보다. `*_decision`과 `*_reason`을 함께 본다. `USE`는 사용 후보, `HOLD`는 추가 검토까지 미사용, `EXCLUDE`는 제외, `INCOMPATIBLE`은 해당 형식으로 직접 사용 불가다. `check_format_fit`의 E 코드는 반대 용도에만 적용된다.
* `python_files`와 `prompt_files`는 실제 적용한 평가 파일의 상대 경로다. 복수 값은 `|`로 구분한다. `check_*` 열은 개별 파일의 결과다. `warnings`는 전처리 및 확인 사항, `duplicate_of`는 중복 대표 행이다.
* `primary_*`, `repeat_*`, `policy_*`에는 각 Codex 판정과 근거, 배정 묶음 번호가 있다. `codex`는 결합한 의미 판정이다. SFT의 P 판정은 근거 텍스트를 생략한다. 추가 판정이 해당하지 않는 행이나 분할 전용 필드도 빈칸이다. 처리 누락은 별도 검증에서 오류가 된다.
* `row_sha256`은 원본 바이트 검증용이다. `input_sha256`·`target_sha256`은 관찰 가능한 입력과 정답을 정규화한 중복 비교용이다. 원본 대화와 DB는 결과 표에 복사하지 않았다. 검토 메모에는 합성 주문·예약 번호가 포함될 수 있다.

## RL 보상 검증 결과 읽기

**선별한 RL 1,318행 중 통신 136행은 동기화 수정이 필요하다.** 학습용 ZIP의 apply_sync.py를 [별도 체크아웃에 적용](dataset_info/NOTICE.md)한다. 원본 과제와 DB, 보상 기준은 수정하지 않았다. 통신 채점기는 기준 행동 성공 직후 단말과 통신사 상태를 동기화한다.

1. [시뮬레이션 결과표](results/rl_validation.csv)의 한 행이 최초 사용 후보 한 과제다. `previous_rl_use`와 `previous_rl_decision`은 최초 정적·의미 검사 판정을 보존한다. 현재 학습용 플래그는 `rl_use`다. 전체 표의 `OUT_OF_SCOPE`는 처음부터 대상 밖이었던 638개 RL 과제다. SFT 행에는 이번 검증 열을 비워 두었다.
2. `reference_reward`와 `noop_reward`는 최종 적용된 환경에서 기준 행동과 무행동으로 얻은 보상이다. 통신은 동기화 수정본을 사용했다. `reward_pair_pass`는 순서대로 1점과 0점이면 1이다. `reward_basis`와 `basis_source`에서 과제의 명시적 기준인지 기본값인지 확인한다. `reference_breakdown`과 `noop_breakdown`은 보상에 반영된 구성 요소다. 상태 단언과 행동 대조는 통과 수와 검사 수로 표시한다.
3. 통신 과제의 `agent_db_match`와 `user_db_match`는 상담원·사용자 DB 일치를 각각 나타낸다. `match_after_sync`는 채점 후 진단값이다. `probe_assertion_*`는 통신 보상 기준을 바꾼 별도 실행 결과다. `without_transfer_reward`는 이관만 생략했을 때의 원본 보상이다. 적용되지 않은 진단은 빈칸이다.
4. `sim_reason`에는 경고까지 모두 표시한다. `sim_status`는 추가 검사까지 합친 PASS·HOLD·EXCLUDE다. `sim_evidence_sha256`은 `sim_evidence_file`이 가리키는 JSONL에서 해당 행을 개행 없이 해시한 값이다. [통신 수정 전후](evidence/sync_runs.jsonl)와 [최초 실행](evidence/rl_runs.jsonl)을 구분한다.
5. `sync_role`은 수정 대상 136행에서 RETEST, 통신 대조군 118행에서 CONTROL이다. `pre_sync_*` 열은 직전 버전의 사용 여부, 판정, 점수, DB 일치 여부, 실행 근거 해시다. `sync_fields_before`와 `sync_fields_after`는 채점 시점에 달랐던 사용자 DB 경로다. 불일치가 없으면 빈칸이다. `omission_rewards`는 표시된 도구만 하나씩 뺀 실험이다. `sync_patch_required=1`이면 수정 전 채점기에서는 올바른 행동으로도 0점이다.

## 고정 결과 재생

프로젝트 루트에서 다음 명령을 실행한다. 결과만 열람할 때는 다운로드나 모델이 필요 없다. 원본을 내려받아 재검증하려면 원본 약 970 MB와 작업 공간을 확보한다.

```bash
python source.py --fetch
python -m unittest discover -s tests
python audit.py replay --workers 4 --out work/rebuilt
python audit.py verify --out work/rebuilt
diff -qr results work/rebuilt
```

`replay`는 Python 평가를 실행하고 [저장한 판정](evidence/primary.csv)을 결합한다. 저장 범위는 `--out`을 생략하면 results다. 1차, 독립 재검토, 정책 재검토의 입력 매핑을 원본에서 모두 재구성하려면 `python audit.py verify-packets`를 추가로 실행한다. 검토자의 결정은 [배정 기록](evidence/assignments.csv)의 단계·묶음 ID로 연결된다. `epoch`는 실행 환경의 초 단위 기록이며 데이터셋의 예약 날짜와 무관하다.

```bash
python export_selected.py
python package_selected.py
```

이 명령은 기본 results를 확인한 뒤 work/selected 아래 SFT·RL JSONL을 쓰고 tau2-selected.zip에 해당 파일, 원본 DB 9개와 인덱스를 묶는다. 함께 제공하는 rl_rewards.csv는 rl.jsonl과 순서가 같은 검증 기록이다. 모델 입력과 분리해 보관한다. [선별본 변경 내역](dataset_info/NOTICE.md)을 참조한다. 모델별 대화 템플릿 변환이나 환경 재실행은 이 추출 단계에 포함하지 않는다.

## 동적 분배와 재시작

* 정적 검사는 `python scan.py --workers 4 --batch 32`로 실행한다. 1~100개의 Python 프로세스를 지정할 수 있다. 현재 실행에서는 CPU에 맞춰 4개를 썼다. 완료한 프로세스에 다음 묶음을 배정하고, 부모 프로세스가 결과를 묶음별 트랜잭션으로 저장한다. work/static.sqlite에 코드 버전, 원본 행 해시, 결과 체크섬이 모두 일치하는 행만 건너뛴다. 중단 후 같은 명령을 실행하면 미저장 행부터 재개한다. `--limit 137`로 부분 실행을 시험할 수 있다.
* Codex 작업은 Python 프로세스와 별개다. 100개의 서로 다른 Codex 서브 에이전트가 동적으로 가져간 작업이 기록돼 있다. work/review.sqlite, work/repeat.sqlite, work/policy.sqlite가 각 단계의 대기열이다. 각 단계에서 작업자는 같은 ID로 `claim`을 반복해 미제출 묶음을 복구한다. `next`는 현재 묶음을 저장한 뒤 다음 미완료 묶음을 가져온다. `save`는 제출만 한다. 저장된 개별 판정은 분할·행 번호가 기본키다.
* 900초 동안 돌려주지 않은 묶음은 다른 작업자가 가져갈 수 있다. 작업자 이탈을 확인했다면 `python review.py release A1`처럼 즉시 반환할 수 있다. 다른 단계에는 대응하는 파일명을 쓴다. 이미 재배정된 작업의 이전 제출은 거부한다. 각 단계의 `status`는 분할, 전체 묶음, 저장 완료, 배정 중, 미배정 순으로 출력한다. `EMPTY`는 해당 작업자가 즉시 받을 일이 없다는 뜻이므로 전체 완료 근거로 사용하지 않는다.
* 진행 중에는 work 디렉터리를 보존한다. 새 코드나 새 프롬프트로 검토할 때는 별도 프로젝트 사본에서 시작한다. 결과를 정식으로 다시 생성하려면 원본과 모든 필수 단계가 완전해야 한다.

## Codex로 새 의미 판정 받기

기존 판정을 그대로 재생하는 명령과 구분한다. 이 작업은 Codex가 검토자 역할을 하는 방식이다. Python이 비공개 API를 호출하거나 임의로 판정값을 만드는 기능은 없다. 새 평가에서는 압축 파일의 새 사본을 준비한 뒤 다음 순서로 진행한다.

1. `python source.py --fetch`와 `python audit.py prepare`를 실행한다. 별도 터미널에서 `python scan.py`를 병행할 수 있다. [WORKER.md](WORKER.md)에 따라 Codex 작업자에게 서로 다른 ID를 최대 100개까지 주고 1차 대기열을 처리한다. 각 작업자는 `python review.py claim A1`으로 시작한다. 결과 형식은 두 [SFT](prompts/sft_alignment.md)·[RL](prompts/rl_alignment.md) 프롬프트에 명시했다.
2. 1차 전체 저장을 확인하고 `python repeat.py prepare`와 `python policy_review.py prepare`를 실행한다. 새 검토자는 원래 판정을 열람하지 않는다. 같은 인력 풀 안에서 `review.py`를 각각 `repeat.py`와 `policy_review.py`로 바꿔 작업한다. 독립 검토는 원 판정자 ID에 같은 묶음을 주지 않는다. 특화 검토는 [추가 정책](prompts/policy_review.md)을 함께 적용한다.
3. `python audit.py freeze`로 각 묶음의 해시 및 필수 행 전체를 원본과 대조하고 evidence를 고정한다. 현재 보상 검증은 최초 후보 집합에 한정된다. 새 판정에서 후보 집합이 달라지면 최종 결합이 중단된다. 이때는 신규 후보 목록과 해당 실행 근거를 별도 버전으로 구성해야 한다. `python audit.py replay`, `python audit.py verify`를 실행한다. 기존 완료본과 비교할 때는 디렉터리를 구분한다. 보고서의 통계는 이번 평가본에 대한 것이므로 새 판정의 통계는 새 summary.json에서 확인한다.

모델을 새로 실행할 때의 일치도와 저장된 결과를 재생할 때의 바이트 일치 여부는 별도 지표다. 명령을 중단한 상태에서는 이전 완료본의 표식을 새 검사의 완료 근거로 사용하지 않는다. 결과 검증이 실패하면 해당 실행은 완료로 간주하지 않는다.
