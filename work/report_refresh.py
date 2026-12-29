import json, csv
from pathlib import Path
from collections import Counter
summary=json.loads(Path('results/summary.json').read_text())
s=summary['simulation']
with open('results/rl_validation.csv',encoding='utf-8-sig') as fin:
 rows=list(csv.DictReader(fin))
assert len(rows)==s['n']==1344 and s['unexecuted']==0
by={r['row_id']:r for r in rows}
for key,code in [('rl:00002','R_SIM_SYNC'),('rl:00040','R_SIM_HANDOFF'),('rl:00053','R_SIM_RETAIL_VARIANT'),('rl:00611','R_SIM_RETAIL_OVERREFUND'),('rl:01350','E_SIM_NOOP')]:
 assert code in by[key]['sim_reason']
counts=Counter(c for r in rows for c in r['sim_reason'].split('|'))
rl=summary['splits']['rl']
total=Counter(rl)+Counter(summary['splits']['sft'])
f=Path('REPORT.md')
doc=f.read_text()
def replace(prefix,line):
 global doc
 curr=[x for x in doc.splitlines() if x.startswith(prefix)]
 assert len(curr)==1,prefix
 doc=doc.replace(curr[0],line)
def tab(key,v,header=None):
 n=sum(v.values());u=v['USE'];h=v['HOLD'];x=v.get('EXCLUDE',0)
 if header=='total':return f'| {key} | {n:,} | **{u:,}** | **{h:,}** | **{x:,}** | {u/n:.2%} |'
 if header=='rl':return f'| {key} | {n:,} | **{u:,}** | {h:,} | {x:,} | {u/n:.2%} |'
 return f'| {key} | {n:,} | {u:,} | {h:,} | {x:,} | {u/n:.2%} |'
replace('**35,513행',f"**35,513행 검사 완료 · 미검사 0행 · 사용 후보 {total['USE']:,}행**")
replace('| RL | 1,982',tab('RL',rl,'rl'))
replace('| 합계 | 35,513',tab('합계',total,'total'))
replace('[전수 판정표]', '[보상 검증표](results/rl_validation.csv) · [전수 판정표](results/audit.csv) · [사용 후보 목록](results/use.csv) · [사유 코드](results/codes.csv) · [기준](PLAN.md) · [검증 결과](results/COMPLETE.json)')
domains=[('airline','항공'),('retail','소매'),('telecom','통신')]
lines=[]
for key,label in domains+[('','합계')]:
 group=s['by_domain'][key] if key else s
 if key:replace('| RL | '+label,tab('RL | '+label,summary['domains']['rl'][key]))
 nums=[group['n'],group['pairs_passed']]+[group['outcome'].get(k,0) for k in ['PASS','HOLD','EXCLUDE']]
 lines.append('| '+label+' | '+' | '.join(f'{v:,}' for v in nums)+' |')
pairs=s['pairs_passed']; allowed=s['outcome']['PASS']
assert allowed==rl['USE'] and s['reward_pairs']=={'1_0':pairs,'0_0':136,'1_1':1}
assert counts['R_SIM_SYNC']==136 and counts['R_SIM_HANDOFF']==15 and counts['R_SIM_RETAIL_OVERREFUND']==1
assert all(not r['tool_errors'] and not r['gold_errors'] for r in rows)
assert all(r['reference_reward']=='1' and r['noop_reward']=='0' for r in rows if r['rl_use']=='1')
assert sum(1 for r in rows if r['reference_reward']=='1' and r['rl_use']=='0' and r['noop_reward']=='0')==pairs-allowed
assert s['probes']=={'1_0':195} and s['transfer_control']=={'0':13,'1':15}
dynamic=sum(1 for r in rows if 'W_DB_DYNAMIC_RESERVATION' in r['warnings'] and r['rl_use']=='1')
print('dynamic reservation warning',dynamic)
prose=f"""**RL은 보상 검증을 통과한 {allowed:,}개 과제를 선별했다.** rl.jsonl은 원본 과제와 같은 바이트를 사용하며 각 과제의 `db_path`에 지정된 스냅샷으로 환경을 초기화한다. 선별본에 포함된 rl_rewards.csv는 실행 근거를 대조하는 용도다. 실제 보상은 학습 중 생성한 행동에 따라 채점한다. 새 예약 ID를 참조하는 {dynamic}개 과제에서는 직전 도구 결과를 사용한다.

## RL 보상 검증 결과

최초 사용 후보 1,344개를 [공식 τ²-bench 고정 버전](https://github.com/sierra-research/tau2-bench/tree/f8de30c298689cbe0117d76a378e7315a17e5bd8)에서 전수 실행했다. 과제마다 초기 상태를 같게 맞춘 뒤 원본 기준 행동을 순서대로 수행하고, 별도 환경에서는 과제 행동을 전혀 하지 않았다. 두 조건을 합쳐 **{s['primary_rollouts']:,}회** 실행했고 기준 행동 도구 호출은 {s['calls']:,}회였다. 미실행 과제와 도구 오류는 모두 0건이었다.

| 도메인 | 검증 대상 | 기준 1점·무행동 0점 | 최종 사용 | 신규 보류 | 신규 제외 |
|---|---:|---:|---:|---:|---:|
{chr(10).join(lines)}

기준 행동과 무행동을 구분한 과제는 **{pairs:,}개({pairs/1344:.2%})**였다. 이 중 {pairs-allowed}개는 이관 누락이나 주문 결과 오류를 추가로 확인해 보류했다. 최초 후보의 **{allowed/1344:.2%}**가 최종 학습 파일에 남았다.

* **통신 136개 보류** — 기준 행동과 무행동이 모두 0점이었다. 기준 행동이 모든 상태 단언을 충족했으나 채점기가 비교하는 사용자 측 DB가 달랐다. 채점 이후 기준 환경을 동기화하자 두 DB가 모두 일치했다. 보상 기준이 생략된 통신 195개를 상태 단언만으로 다시 채점한 별도 실험에서는 모두 1점과 0점으로 구분됐다. 해당 실험으로 원래의 점수나 사용 판정을 바꾸지 않았다.
* **항공 1개 제외** — 무행동에도 1점을 줬다. 승객 변경 결과가 초기 정보와 같아 DB를 그대로 두어도 만점을 받을 수 있었다.
* **이관 15개 보류** — 이관을 포함한 과제 28개에서 해당 호출만 뺐다. 항공 5개와 소매 10개는 만점을 유지했다. 통신 13개는 0점이었다. 이관 자체를 보상으로 구분해야 한다는 보수적인 선별 기준을 적용했다.
* **소매 주문 결과 검산** — {counts['R_SIM_RETAIL_VARIANT']}개에서 변경한 품목이 상품 DB와 달랐고, 1개에서는 취소 후 환불 합계가 결제 합계를 넘었다. 같은 도구가 채점 기준과 비교 대상 양쪽에서 같은 상태를 만들면 공식 DB 일치 검사를 통과할 수 있다.

판정 변경은 최초 후보에 한정했다. 나머지 RL 638개와 SFT 전 행은 이전 판정을 유지했다. 시뮬레이터의 두 역할은 스크립트가 맡았다. 모델의 자유 대화 성공률이나 모든 잘못된 행동에 대한 보상 거부 여부는 이 시험에서 측정하지 않았다. 데이터 배포자가 사용한 환경과 커밋이 동일한지도 확인되지 않았다. 다른 버전에서 사용할 때는 [재실행 절차](simulator/README.md)를 참고한다.

[과제별 실행 근거](evidence/rl_runs.jsonl)에는 원래 점수와 도구 응답 해시가 있다. DB 9개에 걸친 11가지 조건에서 원본 파일을 캐시 없이 읽어 두 조건을 반복했고, 모든 결과가 일치했다. 별도 진단은 [통신](evidence/telecom_probe.jsonl), [이관 생략](evidence/transfer_probe.jsonl), [캐시 대조](evidence/uncached.json)에 구분해 저장했다."""
replace('**RL은 정적',prose)
doc=doc.replace('| rl:00722 |',"""| rl:00002 | 보류 | telecom_1은 기준 행동이 상태 단언 두 개를 모두 충족했지만 사용자 DB 비교에서 불일치해 0점이었다. |
| rl:00040 | 보류 | retail_8은 상담원 이관 호출을 생략해도 1점이었다. |
| rl:00053 | 보류 | retail_14의 기계식 키보드 가격은 상품 DB에서 $272.33인데 주문 변경 결과에는 함께 변경한 노트의 가격 $29.28로 기록됐다. |
| rl:00611 | 보류 | retail_161은 결제 수단 변경 후 취소한 두 주문에서 각각 누적 환불액이 결제액을 초과했다. |
| rl:00722 |""")
doc=doc.replace('| rl:01942 |','| rl:01350 | 제외 | airline_802는 기준 행동 8개를 모두 수행하거나 전부 생략해도 보상이 1점이었다. |\n| rl:01942 |')
f.write_text(doc)
f=Path('README.md')
f.write_text(f.read_text().replace('20,424행',f"{total['USE']:,}행"))
