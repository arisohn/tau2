"""Validate score-time DB evidence, unchanged reference trajectories and negative controls."""
from collections import Counter
import json

from evidence import require
from source import fingerprint, ROOT
from simulator import apply_sync
from simulator.run import COMMIT, digest, encode, DIR
from simulator.sync_run import ACTION_FIELDS, cases, connect, LOG, META, PRE, revision, saved
from simulator.sync_verify import INSTALLED

BASE = ROOT/'evidence/rl_runs.jsonl'
BASE_HASH = '01b3d4bdfb143e7d683a1925ce162379da160f1ba32147c9bb514001844817a6'
FIELDS = ('pre_sync_rl_use pre_sync_rl_decision pre_sync_rl_reason pre_sync_reference_reward '
          'pre_sync_noop_reward pre_sync_reference_db_match pre_sync_agent_db_match pre_sync_user_db_match '
          'pre_sync_evidence_sha256 sync_role sync_patch_required sync_fields_before sync_fields_after '
          'omission_rewards').split()
GOLD = ('gold_agent','gold_user')
PRED = ('predicted_agent','predicted_user')
HANDOFF = 'transfer_to_human_agents'


def snapshot(arm, db):
    for k in GOLD + PRED:
        require(len(db[k]) == 64 and int(db[k],16) >= 0, 'missing DB fingerprint')
    agent = db['gold_agent'] == db['predicted_agent']
    user = db['gold_user'] == db['predicted_user']
    require(agent == arm['agent_db_match'] and user == arm['user_db_match'] and
            (agent and user) == arm['db_match'] and user == (not db['differences']),
            'score-time DB evidence inconsistent')
    require(not arm['errors'] and not arm['gold_errors'] and arm['termination']=='user_stop',
            'incomplete telecom run')


def verify_entry(entry, meta, raw, old, original, installed_hash):
    target = old['rl_reason'] == 'R_SIM_SYNC'
    key = meta['row_id']
    require(entry['meta'] == meta and entry['target'] == target, ('wrong binding', key))
    criteria = json.loads(json.loads(raw)['evaluation_criteria'])
    require(digest(encode(criteria)) == entry['criteria_sha256'], ('criteria changed', key))
    before, after = entry['original'], entry['patched']
    first, last = before['result'],after['result']
    require(first == original and digest(encode(last)) == installed_hash, ('inconsistent replay',key))
    require(all(first[k] == last[k] for k in ('basis','explicit','domain','task','db_path')),
            ('reward basis or task changed',key))
    for arm in ('reference','noop'):
        a,b = first[arm],last[arm]
        for version in (before,after):
            snapshot(version['result'][arm],version[arm])
            require(all(version[arm][k] == version['reference'][k] for k in GOLD), 'gold changed by policy')
        require(all(a[k] == b[k] for k in ('calls','responses_sha256','actions_match','assertions')),
                ('trajectory drift',key))
        require(all(before[arm][k] == after[arm][k] for k in PRED), ('predicted state changed',key))
        require(all(v == b['breakdown'][k] for k,v in a['breakdown'].items() if k != 'DB'),
                ('non-DB reward changed', key))
    require(last['reference']['db_match'] and last['reference']['reward'] == 1 and
            last['noop']['reward'] == 0 and all(last['reference']['assertions']) and
            all(last['reference']['actions_match']), ('reward regression',key))
    expected = {i: act['name'] for i, act in enumerate(criteria['actions'], 1)
                if (target and act['name'] in ACTION_FIELDS) or act['name'] == HANDOFF}
    if target:
        diffs = sorted(ACTION_FIELDS[n] for n in expected.values())
        require(diffs and diffs == [d['field'] for d in before['reference']['differences']] and
                first['reference']['agent_db_match'] and first['basis'] == ['DB','COMMUNICATE']
                and not first['explicit'] and first['reference']['reward']==first['noop']['reward']==0,
                ('incorrect sync diagnosis',key))
        for d in before['reference']['differences']:
            stale = d['field'] == ACTION_FIELDS['refuel_data']
            require(d['gold'] is stale and d['predicted'] is not stale, 'wrong direction of difference')
    else:
        require(first['reference']['reward']==1 and first['noop']['reward']==0, 'bad regression case')
    require([(o['step'], o['name']) for o in entry['omissions']] == list(expected.items()),
            ('omission coverage',key))
    for o in entry['omissions']:
        arm, db = o['arm'], o['db']
        snapshot(arm, db)
        n = len(criteria['actions'])
        require(arm['calls'] == len(arm['responses_sha256']) == n-1 and
                arm['actions_match'] == [i!=o['step'] for i in range(1,n+1)] and
                all(db[k] == after['reference'][k] for k in GOLD) and
                set(arm['breakdown']) == set(last['basis']) and arm['reward'] == 0 and
                not all(arm['breakdown'].values()), ('omission failed',key))
        if target:
            require(not arm['db_match'] and arm['breakdown']['DB']==0, 'invalid DB control')


def manifest():
    return dict(commit=COMMIT, version=revision(), original=apply_sync.ORIGINAL, patched=apply_sync.FIXED,
                target_count=136, control_count=118, pending=0,
                files={p.name:fingerprint(p) for p in [PRE,BASE,LOG,INSTALLED,DIR/'telecom_sync.patch',DIR/'pre_sync.json']})


def inspect_runs(lines):
    require(fingerprint(BASE)==BASE_HASH, 'baseline file changed')
    original = {}
    for line in BASE.read_text().splitlines():
        item = json.loads(line)
        if item['meta']['domain']=='telecom':
            original[item['meta']['row_id']] = (item['result'], digest(line))
    installed = json.loads(INSTALLED.read_text())
    validated = {}
    for (meta, raw, old), line in zip(cases(), lines, strict=True):
        key = meta['row_id']
        entry = json.loads(line)
        first,h = original.pop(key)
        require(h == old['sim_evidence_sha256'], 'baseline row mismatch')
        verify_entry(entry, meta, raw, old, first, installed.pop(key))
        validated[key] = (old, entry, digest(line.strip()))
    require(len(validated)==254 and not installed and not original, 'incomplete sync evidence')
    return validated


def freeze():
    db = connect()
    stored = saved(db)
    db.close()
    tasks = cases()
    require(set(stored)=={m['row_id'] for m,_,_ in tasks}, 'incomplete sync checkpoint')
    lines = [stored[m['row_id']] for m,_,_ in tasks]
    inspect_runs(lines)
    tmp = LOG.with_suffix('.partial')
    tmp.write_text(''.join(line+'\n' for line in lines))
    tmp.replace(LOG)
    tmp = META.with_suffix('.partial')
    tmp.write_text(json.dumps(manifest(), indent=2, sort_keys=True)+'\n')
    tmp.replace(META)
    print('Frozen',len(lines),'telecom comparisons')


def load():
    require(json.loads(META.read_text())==manifest(), 'stale telecom verification')
    return inspect_runs(LOG.read_text().splitlines())


def project(old, entry):
    def fields(label):
        return '|'.join(d['field'] for d in entry[label]['reference']['differences'])
    before = {'pre_sync_'+k: old[k] for k in ('rl_use','rl_decision','rl_reason','reference_reward',
                                             'noop_reward','reference_db_match','agent_db_match','user_db_match')}
    return dict(**before, pre_sync_evidence_sha256=old['sim_evidence_sha256'],
                sync_role='RETEST' if entry['target'] else 'CONTROL', sync_patch_required=int(entry['target']),
                sync_fields_before=fields('original'), sync_fields_after=fields('patched'),
                omission_rewards='|'.join(o['name']+'='+str(int(o['arm']['reward'])) for o in entry['omissions']))


def summary(rows):
    group = [r for r in rows if r.get('sync_role')]
    targets = [r for r in group if r['sync_role']=='RETEST']
    controls = [r for r in group if r['sync_role']=='CONTROL']
    require(len(targets)==136 and len(controls)==118 and all(r['rl_use'] for r in group),'missing telecom passes')
    def count_omissions(g):
        return dict(Counter(i for r in g for i in r['omission_rewards'].split('|') if i))
    return dict(retested=len(targets), regression_controls=len(controls), pending=0,
                reference_calls=sum(r['reference_calls'] for r in targets),
                assertions=sum(int(r['reference_assertions'].split()[0]) for r in targets),
                original_fields=dict(Counter(r['sync_fields_before'] for r in targets)),
                restored=sum(int(r['pre_sync_rl_use'])==0 and r['rl_use']==1 for r in targets),
                control_reward_changes=sum(int(r['pre_sync_reference_reward'])!=r['reference_reward'] or
                    int(r['pre_sync_noop_reward'])!=r['noop_reward'] for r in controls),
                control_db_repairs=sum(r['pre_sync_reference_db_match']=='0' and r['reference_db_match'] for r in controls),
                omissions=count_omissions(targets), handoff_controls=count_omissions(controls),
                original_and_patched_rollouts=4*len(group), installed_repeat_pairs=len(group),
                evaluator_sha256=apply_sync.FIXED)


if __name__=='__main__':
    freeze()
