"""Private process for a single verified installation. Never imports V1 labels."""
from __future__ import annotations

import gc
import hashlib
import importlib.metadata
import json
from pathlib import Path
import sys

from evidence import require
from simulator import apply_sync
from simulator.run import digest, encode
from source import ROOT, fingerprint, records
from v2.simulation import atomic_write, omission_steps


def _collect(engine, raw, domain, patched, evaluator_hash):
    item = json.loads(raw)
    spec = json.loads(item['evaluation_criteria'])
    item['evaluation_criteria'] = spec
    task = engine.Task.model_validate(item)
    criteria = task.evaluation_criteria
    require(not criteria.communicate_info and not criteria.nl_assertions and
            not (task.initial_state and task.initial_state.message_history), 'Unsupported task')
    actions = criteria.actions
    for action in actions:
        if action.name == 'calculate':
            engine.valid_calculation(action.arguments['expression'])

    # The V1 rollout helper records hashes, not response bodies. Observe just the
    # reservation IDs from the reference trajectory, without changing any call.
    bookings = []
    orchestrator = engine.Orchestrator

    class ObserveBookings(orchestrator):
        def run(self):
            simulation = super().run()
            replies = [m for m in simulation.messages if isinstance(m, engine.ToolMessage)]
            for i, (action, reply) in enumerate(zip(actions, replies, strict=True)):
                if action.name == 'book_reservation':
                    response = {} if reply.error else json.loads(reply.content)
                    reservation = response.get('reservation_id')
                    bookings.append(dict(step=i + 1, id_sha256=digest(reservation) if reservation else None,
                                         response_sha256=digest(reply.content)))
            return simulation

    def rollout(sequence, *, reference=False):
        # Calls can mutate the runtime. Keep the original criteria and initial
        # data for every arm, even when dropping an action from the policy.
        result = engine.rollout(task.model_copy(deep=True), domain, item['db_path'], sequence)
        result['errors'] = [dict(step=e['step'], name=e['name'], sha256=digest(e['error']))
                            for e in result['errors']]
        result['gold_errors'] = [digest(e) for e in result['gold_errors']]
        observations = result.pop('retail_observations', [])
        if reference and domain == 'retail':
            # Keep only what is required for catalog and refund checks.
            kept = []
            for text in observations:
                try:
                    order = json.loads(text)
                except ValueError:
                    order = {}
                kept.append(encode({key: order[key] for key in ('order_id', 'items', 'payment_history')
                                    if isinstance(order, dict) and key in order}) if text else '')
            result['retail_observations'] = kept
        return result

    # Only the local adapter's observer changes. The installed evaluator and
    # its independent predicted/gold environments are never replaced.
    try:
        if domain == 'airline':
            engine.Orchestrator = ObserveBookings
        reference = rollout(actions, reference=True)
    finally:
        engine.Orchestrator = orchestrator
    result = dict(task=task.id, domain=domain, db_path=item['db_path'],
                  evaluator_sha256=evaluator_hash, basis=[b.value for b in criteria.reward_basis],
                  explicit='reward_basis' in spec, bookings=bookings, reference=reference,
                  noop=rollout([]), omissions=[])
    if domain != 'telecom' or patched:
        for i in omission_steps(spec):
            result['omissions'].append(dict(step=i + 1, name=actions[i].name,
                                             arm=rollout(actions[:i] + actions[i+1:])))
    return result


def run():
    # In a clean process, source.py is imported from the temporary checkout.
    # simulator.engine binds ROOT/work/tau2 and data from that checkout.
    for requirement in (Path(__file__).resolve().parents[1] / 'simulator/requirements.txt').read_text().splitlines():
        name, version = requirement.split('==')
        if name != 'pip':
            try:
                installed = importlib.metadata.version(name)
            except importlib.metadata.PackageNotFoundError as e:
                raise ValueError('Install simulator/requirements.txt in a separate environment') from e
            require(installed == version, 'Incorrect simulator dependency: ' + name)
    from simulator import engine
    from tau2.evaluator import evaluator, evaluator_env

    job = json.loads((ROOT / 'jobs.json').read_text())
    patched = job['patched']
    expected = apply_sync.FIXED if patched else apply_sync.ORIGINAL
    loaded = Path(evaluator_env.__file__).resolve()
    require(loaded == ROOT / 'work/tau2' / apply_sync.TARGET and fingerprint(loaded) == expected
            and evaluator.EnvironmentEvaluator is evaluator_env.EnvironmentEvaluator,
            'Incorrect loaded evaluator')
    for name, module in tuple(sys.modules.items()):
        if name == 'tau2' or name.startswith('tau2.'):
            require(Path(module.__file__).resolve().is_relative_to(engine.UPSTREAM / 'src'),
                    'Foreign tau2 module: ' + name)
    todo = {entry['row_id']: entry for entry in job['jobs']}
    # Large immutable snapshots otherwise trigger many repeated full scans.
    gc.disable()
    for line, raw in records('rl'):
        key = f'rl:{line:05d}'
        if key not in todo:
            continue
        entry = todo.pop(key)
        require(hashlib.sha256(raw).hexdigest() == entry['row_sha256'], 'Incorrect task')
        result = _collect(engine, raw, entry['domain'], patched, expected)
        text = encode(dict(row_id=key, result=result, version=entry['version']))
        atomic_write(Path(entry['cache']), encode(dict(text=text, sha256=digest(text))))
        gc.collect()
    require(not todo, 'Missing source tasks')


if __name__ == '__main__':
    run()
