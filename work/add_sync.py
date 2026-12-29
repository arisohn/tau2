from pathlib import Path
p=Path('simulator/rewards.py')
s=p.read_text()
def rep(a,b):
 global s
 assert s.count(a)==1,a
 s=s.replace(a,b)
rep('from simulator import retail_checks','from simulator import retail_checks, sync_checks')
rep("    'R_SIM_TOOL':","    'W_SIM_PATCH_REQUIRED':'원본 평가기에서는 기준 행동이 0점이므로 기준 환경 동기화 패치가 필요함',\n    'R_SIM_TOOL':")
rep("without_transfer_reward sim_evidence_sha256').split()", "without_transfer_reward sim_evidence_sha256 '\n        'sim_evidence_file').split() + sync_checks.FIELDS")
rep("reference_calls warnings sim_evidence_sha256').split()", "reference_calls warnings sim_evidence_sha256 sim_evidence_file '\n                 'sync_role sync_patch_required pre_sync_reference_reward pre_sync_noop_reward').split()")
rep('                  simulator_code=code_hash()', '                  sync_manifest_sha256=fingerprint(sync_checks.META),\n                  simulator_code=code_hash()')
rep("    manifest=json.loads(MANIFEST.read_text())", """    manifest=json.loads(MANIFEST.read_text())
    require(manifest['sync_manifest_sha256']==fingerprint(sync_checks.META),'wrong sync manifest')
    telecom=sync_checks.load()""")
rep("""            results[key]=(result,sorted(flags),diag,digest(line.strip()))
    require(len(results)==1344 and not probes and not transfers and not checked,'missing rewards')""",
"""            row_hash=digest(line.strip())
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
    require(len(results)==1344 and not telecom and not probes and not transfers and not checked,'missing rewards')""")
rep("without_transfer_reward=probe.get('handoff',''),sim_evidence_sha256=h)", """without_transfer_reward=probe.get('handoff',''),
                sim_evidence_file='evidence/sync_runs.jsonl' if 'sync' in probe else 'evidence/rl_runs.jsonl',
                sim_evidence_sha256=h,**probe.get('sync',{}))""")
rep("            r['python_files']+='|simulator/retail_checks.py'", """            r['python_files']+='|simulator/retail_checks.py'
        if 'sync' in probe:
            r['python_files']+='|simulator/apply_sync.py|simulator/sync_run.py|simulator/sync_verify.py|simulator/sync_checks.py'""")
rep("                primary_rollouts=len(cohort)*2","                telecom_sync=sync_checks.summary(cohort),\n                primary_rollouts=len(cohort)*2")
p.write_text(s)
p=Path('audit.py')
s=p.read_text()
rep("        dump(tmp/'summary.json',summary)","""        write_csv(tmp/'telecom_sync.csv',rewards.TABLE_FIELDS,
                  [r for r in rows if r.get('sync_role')=='RETEST'],bom=True)
        dump(tmp/'summary.json',summary)""")
rep("                      simulation_manifest_sha256=","""                      sync_retested=summary['simulation']['telecom_sync']['retested'],
                      sync_controls=summary['simulation']['telecom_sync']['regression_controls'],
                      sync_pending=summary['simulation']['telecom_sync']['pending'],
                      simulation_manifest_sha256=""")
rep("    require(set(m['files'])=={'audit.csv','codes.csv','use.csv','summary.json','rl_validation.csv'},'outputs')","""    require((m['sync_retested'],m['sync_controls'],m['sync_pending'])==(136,118,0),'missing telecom')
    require(set(m['files'])=={'audit.csv','codes.csv','use.csv','summary.json','rl_validation.csv','telecom_sync.csv'},'outputs')""")
rep("    admitted=evidence.read_csv(destination/'use.csv')","""    fixed=[{k:r[k] for k in rewards.TABLE_FIELDS} for r in targets if r['sync_role']=='RETEST']
    require(len(fixed)==136 and all(r['pre_sync_rl_reason']=='R_SIM_SYNC' and r['rl_use']=='1'
            and r['sync_patch_required']=='1' for r in fixed) and
            fixed==evidence.read_csv(destination/'telecom_sync.csv'),'wrong retest index')
    admitted=evidence.read_csv(destination/'use.csv')""")
p.write_text(s)
p=Path('package_selected.py')
s=p.read_text()
rep("    for f in (ROOT/'dataset_info').iterdir():","""    recovered=[r for r in pairs if r['sync_patch_required']=='1']
    require(len(recovered)==136 and recovered==read_csv(ROOT/'results/telecom_sync.csv')
            and all(r['rl_use']=='1' and r['reward_basis']=='DB|COMMUNICATE'
                    and r['reference_db_match']=='1' and r['pre_sync_rl_reason']=='R_SIM_SYNC'
                    for r in recovered), 'telecom release mismatch')
    for name in ('apply_sync.py','telecom_sync.patch'):
        paths[name]=ROOT/'simulator'/name
    for f in (ROOT/'dataset_info').iterdir():""")
p.write_text(s)
