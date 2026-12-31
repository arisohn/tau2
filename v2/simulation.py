"""Candidate-driven τ² runs, offline verification and V2 selection rules.

The fixed cohorts and saved model judgements in V1 are never consulted.
Only the pure per-task checks and the pinned engine adapter are shared.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from checks.rl_database import load_db
from decision import grade
from evidence import require
from simulator import apply_sync, rewards
from simulator.run import digest, encode
from source import DATA, MANIFEST, ROOT, fingerprint, records, verify_file
from v2.policies import stage_runtime

FILES = ('sim_candidates.json', 'sim_evidence.jsonl', 'sim_manifest.json')
DEFAULT_BASIS = ['DB', 'COMMUNICATE']
HANDOFF = 'transfer_to_human_agents'
# ToolType.WRITE in the pinned three domains, including user-side controls.
WRITES = set("""
book_reservation cancel_reservation send_certificate update_reservation_baggages
update_reservation_flights update_reservation_passengers suspend_line resume_line
send_payment_request enable_roaming disable_roaming refuel_data set_network_mode_preference
toggle_airplane_mode reseat_sim_card toggle_data toggle_roaming toggle_data_saver_mode
set_apn_settings reset_apn_settings toggle_wifi toggle_wifi_calling connect_vpn disconnect_vpn
grant_app_permission reboot_device make_payment cancel_pending_order exchange_delivered_order_items
modify_pending_order_address modify_pending_order_items modify_pending_order_payment
modify_user_address return_delivered_order_items
""".split())


def atomic_write(path, text):
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False) as file:
        file.write(text)
    Path(file.name).replace(path)


def omission_steps(spec):
    """Leave each write, transfer, or explicitly scored action out separately."""
    score_actions = 'ACTION' in spec.get('reward_basis', DEFAULT_BASIS)
    return [i for i, a in enumerate(spec['actions'])
            if score_actions or a['name'] == HANDOFF or a['name'] in WRITES]


def _spec(row):
    criteria = row['raw']['evaluation_criteria']
    return json.loads(criteria) if isinstance(criteria, str) else criteria


def _unsupported(row):
    spec = _spec(row)
    if spec.get('nl_assertions') or spec.get('communicate_info') or 'NL_ASSERTION' in spec.get('reward_basis', []):
        return 'R_SIM_LANGUAGE'
    if (row['raw'].get('initial_state') or {}).get('message_history'):
        return 'R_SIM_HISTORY'
    if not spec.get('actions'):
        return 'R_SIM_NO_ACTIONS'
    return None


def _plan(candidates, fixture):
    require(type(fixture) is bool, 'Explicit simulation mode required')
    ids = [c['row_id'] for c in candidates]
    require(len(set(ids)) == len(ids), 'Duplicate RL candidates')
    if not fixture and ids:
        require(verify_file('tau2_rl_train.jsonl'), 'RL source file missing or changed')
        for path in {c['raw']['db_path'] for c in candidates}:
            require(path in MANIFEST['files'] and path.startswith('tau2_rl_database/') and verify_file(path),
                    'Missing or changed simulation snapshot')
        source = {f'rl:{n:05d}': raw for n, raw in records('rl')}
    plan = []
    for c in candidates:
        raw = c['raw']
        key, path = c['row_id'], raw['db_path']
        if not fixture:
            require(key in source and hashlib.sha256(source[key]).hexdigest() == c['row_sha256']
                    and json.loads(source[key]) == raw and 'fixture_sim' not in raw, 'Incorrect source row ' + key)
            require(raw['user_scenario']['instructions']['domain'] == c['domain']
                    and MANIFEST['files'][path]['sha256'] == c['db_sha256'], 'Incorrect DB binding ' + key)
        plan.append(dict(row_id=key, domain=c['domain'], source_id=raw['id'], db_path=path,
                         db_sha256=c['db_sha256'], row_sha256=c['row_sha256'], input_sha256=digest(encode(raw)),
                         unsupported=_unsupported(c)))
    return plan


def _version(fixture):
    inputs = ['v2/simulation.py', 'v2/sim_worker.py', 'v2/policies.py', 'simulator/engine.py', 'simulator/apply_sync.py',
              'simulator/retail_checks.py', 'simulator/rewards.py', 'simulator/requirements.txt',
              'simulator/upstream.json', 'simulator/run.py', 'source.py', 'source.json',
              'checks/rl_database.py', 'decision.py']
    return dict(fixture=fixture, commit=None if fixture else apply_sync.COMMIT,
                files={path: fingerprint(ROOT / path) for path in inputs})


def _execute(upstream, jobs, patched, cache):
    """Stage only verified files. Import the original and fixed code in different processes."""
    venv = ROOT / 'work/venv/bin/python'
    executable = os.environ.get('V2_SIM_PYTHON') or (venv if venv.is_file() else sys.executable)
    executable = os.path.abspath(executable)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        root = Path(tmp)
        for name in ('source.py', 'source.json'):
            shutil.copyfile(ROOT / name, root / name)
        (root / 'data').symlink_to(DATA, target_is_directory=True)
        checkout = root / 'work/tau2'
        stage_runtime(upstream, checkout)
        if patched:
            apply_sync.install(checkout)
        (root / 'jobs.json').write_text(encode(dict(patched=patched, jobs=jobs)), encoding='utf-8')
        subprocess.run([executable, '-B', '-m', 'v2.sim_worker'], cwd=root, check=True,
                       env={**os.environ, 'PYTHONPATH': str(ROOT), 'PYTHONNOUSERSITE': '1'})


def _cached(job):
    path = Path(job['cache'])
    if not path.exists():
        return None
    try:
        wrapper = json.loads(path.read_text())
        if digest(wrapper['text']) == wrapper['sha256']:
            data = json.loads(wrapper['text'])
            if data['version'] == job['version'] and data['row_id'] == job['row_id']:
                return data['result']
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return None


def _run(directory, plan, upstream):
    cache = ROOT / 'work/v2/sim-cache' / digest(str(directory.resolve()))
    cache.mkdir(parents=True, exist_ok=True)
    outputs = {m['row_id']: {} for m in plan}
    version = digest(encode(_version(False)))
    for variant in ('original', 'patched'):
        jobs = []
        for meta in plan:
            if meta['unsupported'] or (variant == 'patched' and meta['domain'] != 'telecom'):
                continue
            key = digest(encode([meta, version, variant]))
            jobs.append(dict(meta, version=key, cache=str(cache / (key + '.json'))))
        pending = [job for job in jobs if _cached(job) is None]
        if pending:
            # A clean interpreter for each shard prevents original and patched
            # evaluators from sharing modules. Resume work per completed row.
            count = min(len(pending), int(os.environ.get('V2_SIM_WORKERS', '1')))
            require(count > 0, 'V2_SIM_WORKERS must be positive')
            with ThreadPoolExecutor(max_workers=count) as pool:
                runs = [pool.submit(_execute, upstream, pending[i::count], variant == 'patched', cache)
                        for i in range(count)]
                for run in runs:
                    run.result()
        for job in jobs:
            result = _cached(job)
            require(result is not None, 'Incomplete simulation: ' + job['row_id'])
            outputs[job['row_id']][variant] = result
    require(version == digest(encode(_version(False))), 'Simulator changed during execution')
    return outputs


def _fixture(row, meta):
    """Synthetic evidence only. The production branch cannot read these controls."""
    if meta['unsupported']:
        return {}
    spec = _spec(row)
    actions = spec['actions']
    options = row['raw'].get('fixture_sim', {})
    basis = spec.get('reward_basis', DEFAULT_BASIS)

    def arm(reward, keep):
        calls = sum(keep)
        assertions = [all(keep)] * len(spec.get('env_assertions') or [])
        values = dict(DB=reward, ACTION=int(all(keep)), COMMUNICATE=1, ENV_ASSERTION=int(all(assertions)))
        parts = {k: values[k] for k in basis}
        result = dict(termination='user_stop', calls=calls, errors=[], gold_errors=[],
                      responses_sha256=[digest('fixture' + str(i)) for i, ok in enumerate(keep) if ok],
                      assertions=assertions, actions_match=keep, db_match=bool(reward),
                      reward=int(all(parts.values())), breakdown=parts)
        if row['domain'] == 'retail' and all(keep):
            result['retail_observations'] = [''] * calls
        return result

    variants = {}
    for name in (('original', 'patched') if row['domain'] == 'telecom' else ('original',)):
        reward = options.get('reference_reward', 1)
        controls = []
        if name == 'original' and row['domain'] == 'telecom':
            reward = options.get('pre_sync_reference_reward', reward)
        else:
            for i in omission_steps(spec):
                keep = [j != i for j in range(len(actions))]
                controls.append(dict(step=i+1, name=actions[i]['name'],
                                     arm=arm(options.get('omission_reward', 0), keep)))
        variants[name] = dict(task=meta['source_id'], domain=meta['domain'], db_path=meta['db_path'],
                              evaluator_sha256=digest('fixture-' + name), basis=basis,
                              explicit='reward_basis' in spec, bookings=[], omissions=controls,
                              reference=arm(reward, [True] * len(actions)),
                              noop=arm(options.get('noop_reward', 0), [False] * len(actions)))
    return variants


def _check_bookings(task, result):
    actions = task['evaluation_criteria']['actions']
    reservations = load_db(task['db_path'])['reservations']
    issued, flags = set(), set()
    replies = iter(result['bookings'])
    for step, action in enumerate(actions, 1):
        rid = action['arguments'].get('reservation_id')
        if rid and rid not in reservations:
            if digest(rid) not in issued:
                flags.add('R_SIM_RESERVATION_ID')
            else:
                flags.add('W_SIM_RESERVATION_ID')
        if action['name'] == 'book_reservation':
            reply = next(replies, None)
            require(reply and reply['step'] == step and reply['response_sha256'] ==
                    result['reference']['responses_sha256'][step - 1], 'Missing reservation response')
            if not reply['id_sha256'] or reply['id_sha256'] in issued:
                flags.add('R_SIM_RESERVATION_ID')
            issued.add(reply['id_sha256'])
    require(next(replies, None) is None, 'Extra reservation response')
    return flags


def _check_controls(spec, result):
    flags = set()
    n = len(spec['actions'])
    for i, test in zip(omission_steps(spec), result['omissions'], strict=True):
        name = spec['actions'][i]['name']
        arm = test['arm']
        require(test['step'] == i+1 and test['name'] == name and arm['termination'] == 'user_stop'
                and arm['calls'] == n - 1 == len(arm['responses_sha256'])
                and all(len(h) == 64 for h in arm['responses_sha256'])
                and len(arm['assertions']) == len(spec.get('env_assertions') or [])
                and len(arm['actions_match']) == n, 'Invalid omission control')
        expected = dict(DB=arm['db_match'], ACTION=all(arm['actions_match']),
                        ENV_ASSERTION=all(arm['assertions']), COMMUNICATE=True)
        parts = {k: int(expected[k]) for k in result['basis']}
        require(arm['breakdown'] == parts and arm['reward'] == int(all(parts.values())),
                'Invalid omission score')
        # Only the policy changed. Calls preceding the omission must reproduce.
        reference = result['reference']['responses_sha256']
        require(arm['responses_sha256'][:i] == reference[:i], 'Omission changed preceding responses')
        if name == HANDOFF:
            require(arm['responses_sha256'] == reference[:i] + reference[i+1:],
                    'Handoff omission changed other calls')
        if arm['gold_errors']:
            flags.add('R_SIM_OMISSION_TOOL')
        if arm['errors']:
            # E.g. an update of the deliberately unbooked reservation.
            flags.add('W_SIM_OMISSION_TOOL')
        if arm['reward'] == 1:
            flags.add('R_SIM_HANDOFF' if name == HANDOFF else 'R_SIM_OMISSION')
    return flags


def _assess(row, meta, variants, fixture):
    summary = dict(row_id=meta['row_id'], fixture=fixture, sim_status='HOLD',
                   reference_reward=None, noop_reward=None, pre_sync_reference_reward=None,
                   sync_patch_required=0, reference_calls=None, reference_db_match=None,
                   reward_basis='|'.join(_spec(row).get('reward_basis', DEFAULT_BASIS)),
                   omission_rewards=[], reasons=[], warnings=[])
    if fixture:
        require(variants == _fixture(row, meta), 'Altered fixture evidence')
    if meta['unsupported']:
        require(not variants, 'Unexpected score for unsupported task')
        summary['reasons'] = [meta['unsupported']]
        return summary
    telecom = meta['domain'] == 'telecom'
    require(set(variants) == ({'original', 'patched'} if telecom else {'original'}), 'Missing simulation')
    spec = _spec(row)
    for name, pair in variants.items():
        if not fixture:
            expected = apply_sync.FIXED if name == 'patched' else apply_sync.ORIGINAL
            require(pair['evaluator_sha256'] == expected, 'Incorrect τ² evaluator')
        task = rewards.validate_item(dict(meta=meta, result=pair), meta,
                                     encode(dict(row['raw'], evaluation_criteria=encode(spec))))
    original = variants['original']
    result = variants['patched'] if telecom else original
    ref, noop = result['reference'], result['noop']
    flags = set(rewards.check(task, result))
    flags.update(_check_controls(spec, result))
    if not fixture and meta['domain'] == 'airline':
        flags.update(_check_bookings(task, result))
    if telecom:
        require(original['omissions'] == [], 'Unexpected original controls')
        for arm in ('reference', 'noop'):
            before, after = original[arm], result[arm]
            stable = ['responses_sha256', 'actions_match', 'errors', 'assertions']
            require(all(before[k] == after[k] for k in stable)
                    and all(v == after['breakdown'][k] for k, v in before['breakdown'].items() if k != 'DB'),
                    'Telecom patch changed the policy trajectory or non-DB reward')
            if not fixture:
                for a in (before, after):
                    require(a['db_match'] == (a['agent_db_match'] and a['user_db_match']),
                            'Inconsistent telecom DB checks')
            if before['gold_errors']:
                flags.add('R_SIM_TOOL')
        summary['pre_sync_reference_reward'] = original['reference']['reward']
        if (ref['reward'], noop['reward']) == (1, 0) and (
                original['reference']['reward'], original['noop']['reward']) != (1, 0):
            flags.add('W_SIM_PATCH_REQUIRED')
            summary['sync_patch_required'] = 1
    summary.update(sim_status={'USE': 'PASS', 'HOLD': 'HOLD', 'EXCLUDE': 'EXCLUDE'}[grade(flags)],
                   reference_reward=ref['reward'], noop_reward=noop['reward'],
                   reference_calls=ref['calls'], reference_db_match=ref['db_match'],
                   omission_rewards=[[o['step'], o['name'], o['arm']['reward']] for o in result['omissions']],
                   reasons=sorted(c for c in flags if not c.startswith('W_')),
                   warnings=sorted(c for c in flags if c.startswith('W_')))
    return summary


def _manifest(directory, total, fixture):
    return dict(_version(fixture), rows=total, files_sha256={f: fingerprint(directory / f) for f in FILES[:2]})


def _results(candidates, plan, entries, fixture):
    results = []
    for row, meta, entry in zip(candidates, plan, entries, strict=True):
        require(entry['meta'] == meta and entry['fixture'] is fixture, 'Incorrect simulation evidence binding')
        result = _assess(row, meta, entry['variants'], fixture)
        result['sim_evidence_sha256'] = digest(encode(entry))
        results.append(result)
    return results


def verify(directory: Path, candidates: list[dict], *, fixture: bool) -> list[dict]:
    """Offline replay from the exact task set and per-arm evidence, without τ² imports."""
    plan = _plan(candidates, fixture)
    require(all((directory / f).is_file() for f in FILES), 'Incomplete simulation evidence')
    require(json.loads((directory / FILES[2]).read_text()) == _manifest(directory, len(plan), fixture),
            'Incorrect simulation manifest or modified evidence')
    require(json.loads((directory / FILES[0]).read_text()) == plan, 'Simulation candidate set changed')
    with (directory / FILES[1]).open(encoding='utf-8') as file:
        return _results(candidates, plan, map(json.loads, file), fixture)


def simulate(directory: Path, candidates: list[dict], *, upstream: Path | None, fixture: bool) -> list[dict]:
    """Run current V2 candidates and commit evidence only after all checks complete."""
    directory.mkdir(exist_ok=True, parents=True)
    plan = _plan(candidates, fixture)
    (directory / FILES[2]).unlink(missing_ok=True)
    atomic_write(directory / FILES[0], encode(plan) + '\n')
    if fixture:
        outputs = {m['row_id']: _fixture(c, m) for c, m in zip(candidates, plan, strict=True)}
    else:
        outputs = _run(directory, plan, upstream or ROOT / 'work/tau2')
    entries = [dict(meta=m, fixture=fixture, variants=outputs[m['row_id']]) for m in plan]
    results = _results(candidates, plan, entries, fixture)
    atomic_write(directory / FILES[1], ''.join(encode(entry) + '\n' for entry in entries))
    atomic_write(directory / FILES[2], encode(_manifest(directory, len(plan), fixture)) + '\n')
    return results
