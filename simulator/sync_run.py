"""Paired telecom replays with the original evaluator and the installed one-line patch."""
import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from contextlib import contextmanager
from importlib.util import module_from_spec, spec_from_file_location
import json
from multiprocessing import get_context
from pathlib import Path
import sqlite3
import sys

from evidence import read_csv, require
from source import ROOT, fingerprint
from simulator import apply_sync
from simulator.run import candidates, COMMIT, digest, DIR, encode, runtime, version

PRE = ROOT / 'evidence/pre_sync.csv'
LOG = ROOT / 'evidence/sync_runs.jsonl'
META = ROOT / 'evidence/sync_runs.json'
STORE = ROOT / 'work/sync.sqlite'
SITE = ROOT / 'work/tau2-sync'
PRIOR_SHA = '205409dd57100018cd150ece01af6e78657c7070d5964159161c44789ca020a7'
ACTION_FIELDS = {'refuel_data': 'surroundings.mobile_data_usage_exceeded',
                 'enable_roaming': 'surroundings.roaming_allowed'}


def revision():
    return digest(encode([version(), PRIOR_SHA, *[fingerprint(DIR / name) for name in
        ('sync_run.py', 'apply_sync.py', 'telecom_sync.patch', 'pre_sync.json')]]))


def cases():
    require(fingerprint(PRE) == PRIOR_SHA, 'changed pre-fix cohort')
    prior = read_csv(PRE)
    rows = [(m, raw) for m, raw in candidates() if m['domain'] == 'telecom']
    require(len(prior) == len(rows) == 254, 'telecom coverage')
    targets = []
    for (m, raw), old in zip(rows, prior, strict=True):
        require(all(m[k] == old[k] for k in ('row_id', 'source_id', 'row_sha256')), 'row drift')
        if old['rl_reason'] == 'R_SIM_SYNC':
            targets.append(m['row_id'])
            require((old['rl_decision'], old['reference_reward'], old['noop_reward'],
                     old['reward_basis']) == ('HOLD', '0', '0', 'DB|COMMUNICATE'), 'wrong target')
        else:
            require(old['rl_use'] == '1' and old['sim_status'] == 'PASS', 'wrong control')
    require(len(targets) == 136 and digest(''.join(k+'\n' for k in targets)) ==
            '3bc061d1fd62d505ba479de13190b88bac94ef9b255fffa3a1a7c2d0b7f5ff70', 'wrong hold list')
    return [(m, raw, old) for (m, raw), old in zip(rows, prior, strict=True)]


def setup():
    runtime()
    require(COMMIT == apply_sync.COMMIT, 'wrong commit')
    upstream = ROOT / 'work/tau2'
    # This is a separate, usable patched runtime. The original checkout is never modified.
    for name, expected in json.loads((DIR/'upstream.json').read_text()).items():
        dest = SITE / name
        if not dest.exists():
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_bytes((upstream/name).read_bytes())
        if name == apply_sync.TARGET:
            apply_sync.install(SITE)
            expected = apply_sync.FIXED
        require(fingerprint(dest) == expected, ('unexpected patched runtime file', name))


def init_worker():
    global engine, evaluator, unmodified, repaired
    from simulator import engine
    from tau2.evaluator import evaluator
    unmodified = evaluator.EnvironmentEvaluator
    require(fingerprint(Path(sys.modules[unmodified.__module__].__file__)) == apply_sync.ORIGINAL, 'bad baseline')
    path = apply_sync.install(SITE, check=True)
    spec = spec_from_file_location('tau2.evaluator.gold_sync', path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    repaired = module.EnvironmentEvaluator


def differences(gold, pred, prefix=''):
    if isinstance(gold, dict) and isinstance(pred, dict):
        return [d for k in sorted(set(gold) | set(pred))
                for d in differences(gold.get(k), pred.get(k), prefix+'.'+k if prefix else k)]
    if gold == pred:
        return []
    diff = dict(field=prefix)
    if type(gold) is bool and type(pred) is bool:
        diff.update(gold=gold, predicted=pred)
    return [diff]


@contextmanager
def observe(cls):
    # Read the two real hashes in calculate_reward *before* assertion checks and
    # post-score diagnostics. Do not substitute any environment, call or score.
    records = []
    frame_code = cls.calculate_reward.__func__.__code__
    def record(frame, event, value):
        if event != 'return' or frame.f_code.co_name != 'get_user_db_hash':
            return
        caller = frame.f_back
        if caller is None or caller.f_code is not frame_code:
            return
        obj = frame.f_locals['self']
        role = 'gold' if obj is caller.f_locals['gold_environment'] else 'predicted'
        records.append((role, obj.get_db_hash(), value, obj.user_tools.db.model_dump(mode='json')))
    previous = sys.getprofile()
    evaluator.EnvironmentEvaluator = cls
    sys.setprofile(record)
    try:
        yield records
    finally:
        sys.setprofile(previous)
        evaluator.EnvironmentEvaluator = unmodified


def at_score(records, result):
    require([r[0] for r in records] == ['gold','predicted'], 'missing score-time evidence')
    (_, ga, gu, gold), (_, pa, pu, pred) = records
    require(result['db_match'] == (ga == pa and gu == pu), 'DB score mismatch')
    return dict(gold_agent=ga, gold_user=gu, predicted_agent=pa, predicted_user=pu,
                differences=differences(gold, pred))


def replay(meta, raw, old):
    target = old['rl_reason'] == 'R_SIM_SYNC'
    task = json.loads(raw)
    task['evaluation_criteria'] = json.loads(task['evaluation_criteria'])
    entry = dict(meta=meta, target=target, criteria_sha256=digest(encode(task['evaluation_criteria'])))
    for label, cls in [('original', unmodified), ('patched', repaired)]:
        with observe(cls) as snapshots:
            result = engine.run_one(raw)
        require(len(snapshots) == 4, 'wrong number of DB comparisons')
        entry[label] = dict(result=result, reference=at_score(snapshots[:2], result['reference']),
                            noop=at_score(snapshots[2:], result['noop']))
    task = engine.Task.model_validate(task)
    actions = task.evaluation_criteria.actions
    entry['omissions'] = []
    for i, action in enumerate(actions):
        if not ((target and action.name in ACTION_FIELDS) or action.name == 'transfer_to_human_agents'):
            continue
        # Remove one action only from the policy. Gold actions and basis stay intact.
        with observe(repaired) as snapshots:
            arm = engine.rollout(task, 'telecom', meta['db_path'], actions[:i] + actions[i+1:])
        entry['omissions'].append(dict(step=i+1, name=action.name, arm=arm, db=at_score(snapshots, arm)))
    return entry


def connect():
    db = sqlite3.connect(STORE, timeout=60)
    db.execute('pragma journal_mode=wal')
    db.execute('pragma synchronous=FULL')
    db.execute('create table if not exists sync(ver,id,item,checksum,primary key(ver,id))')
    return db


def saved(db):
    return {k: text for k,text,h in db.execute('select id,item,checksum from sync where ver=?',
                                               (revision(),)) if digest(text) == h}


def main(args):
    jobs = cases()
    db = connect()
    done = saved(db)
    require(set(done) <= {m['row_id'] for m,_,_ in jobs}, 'unknown checkpoint')
    todo = [j for j in jobs if j[0]['row_id'] not in done or args.rerun]
    todo.sort(key=lambda j: j[2]['rl_reason'] != 'R_SIM_SYNC')
    print('saved', len(done), 'pending', len(todo), 'total', len(jobs), flush=True)
    if args.status:
        return
    setup()
    ver = revision()
    if args.limit:
        todo = todo[:args.limit]
    with ProcessPoolExecutor(max_workers=args.workers, initializer=init_worker,
                             mp_context=get_context('fork')) as pool:
        futures = {pool.submit(replay, *j): j[0]['row_id'] for j in todo}
        for i, f in enumerate(as_completed(futures), 1):
            key = futures[f]
            item = f.result()
            text = encode(item)
            require(key == item['meta']['row_id'] and done.get(key, text) == text, ('replay mismatch', key))
            with db:
                db.execute('insert or replace into sync values (?,?,?,?)', (ver,key,text,digest(text)))
            if i % 25 == 0:
                print('committed', i, 'of', len(todo), flush=True)
    current = saved(db)
    db.close()
    print('complete pairs', len(current), 'missing', len(jobs)-len(current), flush=True)
    if not args.limit:
        require(len(current) == len(jobs), 'missing telecom results')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--workers', type=int, default=4, choices=range(1,101))
    parser.add_argument('--limit', type=int)
    parser.add_argument('--status', action='store_true')
    parser.add_argument('--rerun', action='store_true')
    main(parser.parse_args())
