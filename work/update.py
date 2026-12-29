from pathlib import Path
p=Path('simulator/rewards.py')
s=p.read_text().replace("from simulator.telecom import PATH as PROBE","from simulator.telecom import PATH as PROBE\nfrom simulator.transfer import PATH as TRANSFER, NAME as HANDOFF")
s=s.replace("    **retail_checks.CODES","    'R_SIM_HANDOFF':'다른 호출은 유지하고 상담원 이관만 생략해도 보상 1을 받아 이관 여부가 구분되지 않음',\n    **retail_checks.CODES")
s=s.replace("probe_assertion_noop sim_evidence_sha256", "probe_assertion_noop without_transfer_reward sim_evidence_sha256")
s=s.replace("[LOG,PROBE]", "[LOG,PROBE,TRANSFER]")
s=s.replace('    results={}\n    with LOG.open()', '''    omitted=[json.loads(line) for line in TRANSFER.read_text().splitlines()]
    transfers={t['row_id']:t for t in omitted}
    require(len(omitted)==len(transfers)==28,'incomplete handoff control')
    results={}
    with LOG.open()''')
s=s.replace("            results[key]=(result,check(task,result),p or {},digest(line.strip()))", """            flags=check(task,result)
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
            results[key]=(result,sorted(flags),diag,digest(line.strip()))""")
s=s.replace("and not probes,'missing rewards'", "and not probes and not transfers,'missing rewards'")
s=s.replace("if probe else '',","if 'reference' in probe else '',").replace("sim_evidence_sha256=h)","without_transfer_reward=probe.get('handoff',''),sim_evidence_sha256=h)")
s=s.replace("        if probe:\n            r['python_files']+='|simulator/telecom.py'", """        if 'reference' in probe:
            r['python_files']+='|simulator/telecom.py'
        if 'handoff' in probe:
            r['python_files']+='|simulator/transfer.py'""")
s=s.replace("                probes=dict(Counter", """                transfer_control=dict(Counter(str(r['without_transfer_reward']) for r in cohort
                                              if r['without_transfer_reward']!='')),
                probes=dict(Counter""")
p.write_text(s)
p=Path('audit.py')
s=p.read_text().replace('import decision\n','import decision\nfrom simulator import rewards\n')
s=s.replace("def dump(path,obj):","FIELDS+=rewards.FIELDS\n\ndef dump(path,obj):")
s=s.replace("    codes=decision.catalog()","    rewards.apply(rows)\n    codes={**decision.catalog(),**rewards.catalog()}")
s=s.replace("    summary=decision.summary(rows,labels)","    summary=decision.summary(rows,labels)\n    summary['simulation']=rewards.summary(rows)")
s=s.replace("        dump(tmp/'summary.json',summary)", """        write_csv(tmp/'rl_validation.csv',rewards.TABLE_FIELDS,
                  [r for r in rows if r.get('previous_rl_use')],bom=True)
        dump(tmp/'summary.json',summary)""")
s=s.replace("                      decisions_sha256=", """                      simulated=summary['simulation']['n'],simulation_pending=summary['simulation']['unexecuted'],
                      simulation_manifest_sha256=fingerprint(rewards.MANIFEST),
                      decisions_sha256=""")
s=s.replace("    require(set(m['files'])=={'audit.csv','codes.csv','use.csv','summary.json'},'outputs')","""    require(m['simulated']==1344 and m['simulation_pending']==0 and
            m['simulation_manifest_sha256']==fingerprint(rewards.MANIFEST),'incomplete simulation')
    require(set(m['files'])=={'audit.csv','codes.csv','use.csv','summary.json','rl_validation.csv'},'outputs')""")
s=s.replace("    admitted=evidence.read_csv(destination/'use.csv')","""    simulations=rewards.load()
    with (destination/'audit.csv').open(encoding='utf-8-sig',newline='') as stream:
        tasks=[r for r in csv.DictReader(stream) if r['split']=='rl']
    targets=[r for r in tasks if r['previous_rl_use']=='1']
    require(len(targets)==1344 and {r['row_id'] for r in targets}==set(simulations),'wrong RL cohort')
    for r in tasks:
        key=r['row_id']
        if key not in simulations:
            require(r['rl_use']=='0' and r['sim_status']=='OUT_OF_SCOPE' and
                    r['rl_decision']==r['previous_rl_decision'],('untested decision changed',key))
            continue
        view=rewards.project(simulations[key])
        require(all(str(v)==r[k] for k,v in view.items()),('wrong simulation join',key))
        require(r['rl_use']==str(int(view['sim_status']=='PASS')) and
                r['rl_decision']==decision.grade(simulations[key][1]),('wrong release',key))
    require([{k:r[k] for k in rewards.TABLE_FIELDS} for r in targets]==
            evidence.read_csv(destination/'rl_validation.csv'),'validation index mismatch')
    admitted=evidence.read_csv(destination/'use.csv')""")
p.write_text(s)
