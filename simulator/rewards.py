"""Join actual τ² run evidence to the immutable 1,344-row baseline and apply the release checks."""
from collections import Counter
import json
from pathlib import Path

from decision import grade
from evidence import require, read_csv
from source import ROOT, fingerprint
from simulator import retail_checks, sync_checks
from simulator.run import candidates, COMMIT, completed, connect, DIR, digest, encode, version
from simulator.telecom import PATH as PROBE
from simulator.transfer import PATH as TRANSFER, NAME as HANDOFF

LOG=ROOT/'evidence/rl_runs.jsonl'
UNCACHED=ROOT/'evidence/uncached.json'
MANIFEST=ROOT/'evidence/rl_runs.json'
CODES={
    'E_SIM_NOOP':'무행동으로도 보상 1을 받아 과제 수행과 구분되지 않음',
    'E_SIM_REFERENCE':'원본 기준 행동의 공식 보상이 1이 아님',
    'R_SIM_SYNC':'기준 행동의 보상이 0이지만 통신 기준 환경을 사후 동기화하면 양쪽 DB가 모두 일치함',
    'W_SIM_PATCH_REQUIRED':'원본 평가기에서는 기준 행동이 0점이므로 기준 환경 동기화 패치가 필요함',
    'R_SIM_TOOL':'기준 실행 또는 평가기 내부의 기준 행동 재생 중 도구 오류가 발생함',
    'R_SIM_ASSERTION':'기준 행동에서 명시된 상태 단언이 충족되지 않음',
    'R_SIM_ACTION':'기준 행동의 공식 행동 대조 결과에 불일치가 있음',
    'W_SIM_DB_NOT_SCORED':'명시된 보상 기준에 DB 비교가 포함되지 않아 DB 불일치가 점수에 반영되지 않음',
    'W_SIM_ASSERT_NOT_SCORED':'상태 단언이 있지만 기본 보상 기준에 포함되지 않음',
    'R_SIM_HANDOFF':'다른 호출은 유지하고 상담원 이관만 생략해도 보상 1을 받아 이관 여부가 구분되지 않음',
    **retail_checks.CODES
}
FIELDS=('previous_rl_use previous_rl_decision sim_status sim_reason reward_basis basis_source '
        'reference_reward noop_reward reward_delta reward_pair_pass reference_calls tool_errors gold_errors '
        'reference_db_match noop_db_match reference_assertions noop_assertions reference_actions_match '
        'reference_breakdown noop_breakdown agent_db_match user_db_match match_after_sync '
        'probe_assertion_reward probe_assertion_noop without_transfer_reward sim_evidence_sha256 '
        'sim_evidence_file').split() + sync_checks.FIELDS
TABLE_FIELDS=['row_id','source_file','line','source_id','domain','db_path','row_sha256',*FIELDS,
              'rl_use','rl_decision','rl_reason','warnings','python_files','prompt_files']
SELECTED_FIELDS=('row_id source_id domain db_path row_sha256 sim_status reference_reward noop_reward '
                 'reward_basis basis_source reference_calls warnings sim_evidence_sha256 sim_evidence_file '
                 'sync_role sync_patch_required pre_sync_reference_reward pre_sync_noop_reward').split()

def code_hash():
    return digest(encode({p.name:fingerprint(p) for p in sorted(DIR.glob('*.py'))}))

def validate_item(entry,meta,raw):
    require(entry['meta']==meta,('mismatched simulation row',meta['row_id']))
    result=entry['result']
    for k,v in [('domain','domain'),('task','source_id'),('db_path','db_path')]:
        require(result[k]==meta[v],('wrong task',meta['row_id']))
    task=json.loads(raw)
    crit=json.loads(task['evaluation_criteria'])
    task['evaluation_criteria']=crit
    basis=crit.get('reward_basis',['DB','COMMUNICATE'])
    require(result['basis']==basis and result['explicit']==('reward_basis' in crit),'reward basis changed')
    na=len(crit['actions'])
    ne=len(crit.get('env_assertions') or [])
    for name,n in [('reference',na),('noop',0)]:
        arm=result[name]
        require(arm['termination']=='user_stop' and n==arm['calls']==len(arm['responses_sha256']),
                ('incomplete rollout',meta['row_id'],name))
        require(all(len(h)==64 for h in arm['responses_sha256']),'response digest missing')
        require(len(arm['assertions'])==ne and len(arm['actions_match'])==na,'check count')
        require(set(arm['breakdown'])==set(basis) and arm['reward'] in (0.0,1.0)
                and all(v in (0.0,1.0) for v in arm['breakdown'].values())
                and arm['reward']==float(all(arm['breakdown'].values())),'inconsistent score')
        expected={'DB':arm['db_match'],'ACTION':all(arm['actions_match']),
                  'ENV_ASSERTION':all(arm['assertions']),'COMMUNICATE':True}
        require(all(arm['breakdown'][b]==float(expected[b]) for b in basis),'component mismatch')
        if name=='noop':
            require(not arm['errors'] and not any(arm['actions_match']),'control is not empty')
    if result['domain']=='retail':
        require(len(result['reference']['retail_observations'])==na,'retail outputs missing')
    return task

def check(task,result):
    ref,noop=result['reference'],result['noop']
    basis=result['basis']
    codes=set()
    if noop['reward']!=0:
        codes.add('E_SIM_NOOP')
    if ref['reward']!=1:
        sync=('DB' in basis and not ref['db_match'] and ref.get('agent_db_match') and
              not ref.get('user_db_match') and ref.get('match_after_sync') and all(ref['assertions']))
        codes.add('R_SIM_SYNC' if sync else 'E_SIM_REFERENCE')
    if ref['errors'] or ref['gold_errors'] or noop['gold_errors']:
        codes.add('R_SIM_TOOL')
    if not all(ref['assertions']):
        codes.add('R_SIM_ASSERTION')
    if not all(ref['actions_match']):
        codes.add('R_SIM_ACTION')
    if 'DB' not in basis and not ref['db_match']:
        codes.add('W_SIM_DB_NOT_SCORED')
    if 'ENV_ASSERTION' not in basis and ref['assertions']:
        codes.add('W_SIM_ASSERT_NOT_SCORED')
    if result['domain']=='retail':
        codes.update(retail_checks.check(task,ref['retail_observations']))
    return sorted(codes)

def freeze():
    db=connect()
    runs=completed(db,version())
    db.close()
    cases=list(candidates())
    require(len(runs)==1344 and set(runs)=={m['row_id'] for m,_ in cases},'incomplete τ² execution')
    temp=LOG.with_suffix('.partial')
    with temp.open('w',encoding='utf8') as output:
        for meta,raw in cases:
            item=runs[meta['row_id']]
            task=validate_item(item,meta,raw)
            item['raw_result_sha256']=digest(encode(item['result']))
            ref=item['result']['reference']
            if 'retail_observations' in ref:
                # Keep only the fields needed to recheck retail state; raw response hashes remain.
                for i,original in enumerate(ref['retail_observations']):
                    if not original:
                        continue
                    require(digest(original)==ref['responses_sha256'][i],'wrong retail observation')
                    try:
                        body=json.loads(original)
                    except ValueError:
                        body={}
                    ref['retail_observations'][i]=encode({k:body[k] for k in
                        ('order_id','items','payment_history') if isinstance(body,dict) and k in body})
            output.write(encode(item)+'\n')
    temp.replace(LOG)
    manifest=dict(commit=COMMIT,engine_version=version(),rows=len(cases),unexecuted=0,
                  sync_manifest_sha256=fingerprint(sync_checks.META),
                  simulator_code=code_hash(),files={f.name:fingerprint(f) for f in [LOG,PROBE,TRANSFER,UNCACHED]})
    MANIFEST.write_text(json.dumps(manifest,indent=2,sort_keys=True)+'\n')
    print('Verified and frozen',len(load()),'pairs')

def load():
    manifest=json.loads(MANIFEST.read_text())
    require(manifest['sync_manifest_sha256']==fingerprint(sync_checks.META),'wrong sync manifest')
    telecom=sync_checks.load()
    require(manifest['rows']==1344 and manifest['unexecuted']==0 and manifest['commit']==COMMIT and
            manifest['engine_version']==version() and manifest['simulator_code']==code_hash(),'stale reward evidence')
    for p in [LOG,PROBE,TRANSFER,UNCACHED]:
        require(manifest['files'][p.name]==fingerprint(p),'corrupted simulator evidence')
    probe=[json.loads(t) for t in PROBE.read_text().splitlines()]
    probes={r['row_id']:r for r in probe}
    require(len(probes)==len(probe)==195,'incomplete sensitivity check')
    omitted=[json.loads(line) for line in TRANSFER.read_text().splitlines()]
    transfers={t['row_id']:t for t in omitted}
    require(len(omitted)==len(transfers)==28,'incomplete handoff control')
    independent=json.loads(UNCACHED.read_text())
    checked={r['row_id']:r for r in independent}
    require(len(checked)==len(independent)==11 and len({r['db_path'] for r in independent})==9,
            'uncached cross-check coverage')
    results={}
    with LOG.open() as f:
        for (meta,raw),line in zip(candidates(),f,strict=True):
            item=json.loads(line)
            task=validate_item(item,meta,raw)
            result=item['result']
            key=meta['row_id']
            if key in checked:
                fresh=checked.pop(key)
                require(fresh['raw_result_sha256']==item['raw_result_sha256'] and
                        fresh['source_id']==result['task'] and fresh['db_path']==result['db_path'] and
                        fresh['basis']==result['basis'],'uncached check mismatch')
            p=probes.pop(key,None)
            if result['domain']=='telecom' and not result['explicit']:
                require(p and p['source_id']==result['task'] and p['input_sha256']==meta['row_sha256'] and
                        p['probe_basis']==['ENV_ASSERTION'] and
                        p['response_sha256']==digest(encode(result['reference']['responses_sha256'])) and
                        all(p[k]==float(all(result[k]['assertions'])) for k in ('reference','noop')),
                        'invalid sensitivity check')
            else:
                require(p is None,'unexpected probe')
            flags=check(task,result)
            diag=dict(p or {})
            actions=task['evaluation_criteria']['actions']
            keep=[a['name']!=HANDOFF for a in actions]
            if not all(keep):
                t=transfers.pop(key)
                control=t['result']
                require(t['source_id']==result['task'] and t['input_sha256']==meta['row_sha256'] and
                        control['termination']=='user_stop' and control['calls']==sum(keep) and
                        control['actions_match']==keep and not control['errors'] and
                        not control['gold_errors'] and control['reward'] in (0.,1.) and
                        control['reward']==float(all(control['breakdown'].values())) and
                        set(control['breakdown'])==set(result['basis']) and
                        control['responses_sha256']==[v for v,retain in
                            zip(result['reference']['responses_sha256'],keep,strict=True) if retain],
                        (key,'invalid transfer control'))
                diag['handoff']=int(control['reward'])
                if control['reward']==1:
                    flags.append('R_SIM_HANDOFF')
            row_hash=digest(line.strip())
            if result['domain']=='telecom':
                old,entry,patched_hash=telecom.pop(key)
                require(old['sim_evidence_sha256']==row_hash and old['rl_decision']==grade(flags)
                        and old['sim_reason']==('|'.join(sorted(flags)) or 'PASS'), 'prior decision mismatch')
                result=entry['patched']['result']
                validate_item(dict(meta=meta,result=result),meta,raw)
                flags=check(task,result)
                if 'handoff' in diag:
                    controls=[o for o in entry['omissions'] if o['name']==HANDOFF]
                    require(len(controls)==1 and diag['handoff']==controls[0]['arm']['reward']==0,
                            'handoff reward changed')
                require(grade(flags)=='USE', ('patched task failed',key))
                if entry['target']:
                    flags.append('W_SIM_PATCH_REQUIRED')
                diag['sync']=sync_checks.project(old,entry)
                row_hash=patched_hash
            results[key]=(result,sorted(flags),diag,row_hash)
    require(len(results)==1344 and not telecom and not probes and not transfers and not checked,'missing rewards')
    return results

def project(outcome):
    result,codes,probe,h=outcome
    a,b=result['reference'],result['noop']
    def optional_flag(k):
        return int(a[k]) if k in a else ''
    def met(x):
        return f"{sum(x)} of {len(x)}" if x else ''
    return dict(sim_status='PASS' if grade(codes)=='USE' else grade(codes),
                sim_reason='|'.join(codes) or 'PASS',reward_basis='|'.join(result['basis']),
                basis_source='explicit' if result['explicit'] else 'default',
                reference_reward=int(a['reward']),noop_reward=int(b['reward']),
                reward_delta=int(a['reward']-b['reward']),reward_pair_pass=int(a['reward']==1. and b['reward']==0.),
                reference_calls=a['calls'],
                tool_errors=encode(a['errors']) if a['errors'] else '',
                gold_errors=encode(sorted(set(a['gold_errors']+b['gold_errors']))) if
                    a['gold_errors'] or b['gold_errors'] else '',
                reference_db_match=int(a['db_match']),noop_db_match=int(b['db_match']),
                reference_assertions=met(a['assertions']),noop_assertions=met(b['assertions']),
                reference_actions_match=met(a['actions_match']),
                reference_breakdown=encode(a['breakdown']),noop_breakdown=encode(b['breakdown']),
                agent_db_match=optional_flag('agent_db_match'),user_db_match=optional_flag('user_db_match'),
                match_after_sync=optional_flag('match_after_sync'),
                probe_assertion_reward=int(probe['reference']) if 'reference' in probe else '',
                probe_assertion_noop=int(probe['noop']) if 'reference' in probe else '',without_transfer_reward=probe.get('handoff',''),
                sim_evidence_file='evidence/sync_runs.jsonl' if 'sync' in probe else 'evidence/rl_runs.jsonl',
                sim_evidence_sha256=h,**probe.get('sync',{}))

def apply(rows):
    results=load()
    require({r['row_id'] for r in rows if r['rl_use']}==set(results),
            'Static RL cohort changed. A new simulation run is required.')
    for r in rows:
        if r['split']!='rl':
            continue
        r.update(previous_rl_use=r['rl_use'],previous_rl_decision=r['rl_decision'])
        if not r['rl_use']:
            r['sim_status']='OUT_OF_SCOPE'
            continue
        key=r['row_id']
        outcome=results[key]
        result,codes,probe,h=outcome
        require(result['task']==r['source_id'] and result['db_path']==r['db_path'],'row identity')
        r.update(project(outcome))
        r['checks']['tau2']=codes
        r['decision']=r['rl_decision']=grade(codes)
        r['rl_use']=int(r['decision']=='USE')
        r['reasons']=r['rl_reason']='|'.join(c for c in codes if not c.startswith('W_')) or 'PASS'
        r['warnings']='|'.join(sorted(set(filter(None,r['warnings'].split('|')))|
                                      {c for c in codes if c.startswith('W_')}))
        r['python_files']+='|simulator/run.py|simulator/engine.py|simulator/rewards.py'
        if 'reference' in probe:
            r['python_files']+='|simulator/telecom.py'
        if 'handoff' in probe:
            r['python_files']+='|simulator/transfer.py'
        if r['domain']=='retail':
            r['python_files']+='|simulator/retail_checks.py'
        if 'sync' in probe:
            r['python_files']+='|simulator/apply_sync.py|simulator/sync_run.py|simulator/sync_verify.py|simulator/sync_checks.py'

def summary(rows):
    cohort=[r for r in rows if r.get('previous_rl_use')]
    require(len(cohort)==1344,'wrong cohort')
    def breakdown(group):
        return dict(n=len(group),pairs_passed=sum(r['reward_pair_pass'] for r in group),outcome=dict(Counter(r['sim_status'] for r in group)),
                    reward_pairs=dict(Counter(str(r['reference_reward'])+'_'+str(r['noop_reward']) for r in group)))
    return dict(**breakdown(cohort),unexecuted=0,commit=COMMIT,calls=sum(r['reference_calls'] for r in cohort),
                telecom_sync=sync_checks.summary(cohort),
                primary_rollouts=len(cohort)*2,uncached_repeat_pairs=11,by_domain={d:breakdown([r for r in cohort if r['domain']==d])
                         for d in ('airline','retail','telecom')},
                by_basis={b:breakdown([r for r in cohort if r['reward_basis']==b])
                          for b in sorted({r['reward_basis'] for r in cohort})},
                transfer_control=dict(Counter(str(r['without_transfer_reward']) for r in cohort
                                              if r['without_transfer_reward']!='')),
                probes=dict(Counter(str(r['probe_assertion_reward'])+'_'+str(r['probe_assertion_noop'])
                                    for r in cohort if r['probe_assertion_reward']!='')))

def catalog():
    return {k:dict(code=k,meaning_ko=v,file=('simulator/retail_checks.py' if k in retail_checks.CODES
                                               else 'simulator/rewards.py')) for k,v in CODES.items()}

if __name__=='__main__':
    freeze()
