"""Synthetic control tests plus an opt-in, live, isolated simulator check."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from simulator import apply_sync
from source import MANIFEST, records
from v2 import simulation as sim


def candidate(n, *, domain='airline', name='cancel_reservation', **options):
    raw = dict(id=f'{domain}_{n}', db_path='synthetic.json', fixture_sim=options,
               evaluation_criteria={'actions': [dict(name=name, arguments={})]})
    return dict(row_id=f'rl:{n:05d}', domain=domain, row_sha256='a' * 64, db_sha256='b' * 64, raw=raw)


class SimulatorTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def simulate(self, rows):
        results = sim.simulate(self.root, rows, upstream=None, fixture=True)
        self.assertEqual(results, sim.verify(self.root, rows, fixture=True))
        self.assertTrue(all(r['fixture'] for r in results))
        return results

    def test_pairs_and_controls(self):
        rows = [candidate(101), candidate(102, noop_reward=1), candidate(103, reference_reward=0),
                candidate(104, omission_reward=1),
                candidate(105, name='transfer_to_human_agents', omission_reward=1)]
        results = self.simulate(rows)
        self.assertEqual([r['sim_status'] for r in results], ['PASS', 'EXCLUDE', 'EXCLUDE', 'HOLD', 'HOLD'])
        self.assertEqual([r['reasons'] for r in results], [
            [], ['E_SIM_NOOP'], ['E_SIM_REFERENCE'], ['R_SIM_OMISSION'], ['R_SIM_HANDOFF']])

    def test_unsupported_not_scored(self):
        rows = [candidate(1), candidate(2), candidate(3)]
        rows[0]['raw']['evaluation_criteria']['nl_assertions'] = ['Say it']
        rows[1]['raw']['initial_state'] = {'message_history': [{'role': 'user'}]}
        rows[2]['raw']['evaluation_criteria']['actions'] = []
        self.assertEqual([r['reasons'] for r in self.simulate(rows)],
                         [['R_SIM_LANGUAGE'], ['R_SIM_HISTORY'], ['R_SIM_NO_ACTIONS']])
        for r in sim.verify(self.root, rows, fixture=True):
            self.assertEqual((r['sim_status'], r['reference_reward'], r['noop_reward']), ('HOLD', None, None))

    def test_candidate_changes_and_missing_records(self):
        self.assertEqual(self.simulate([]), [])
        # Arbitrary IDs and candidate counts outside the V1 cohort.
        rows = [candidate(2201), candidate(2701)]
        self.simulate(rows)
        for other in [rows[:-1], rows[::-1], rows + [candidate(3300)], rows + rows]:
            with self.assertRaises(ValueError):
                sim.verify(self.root, other, fixture=True)
        with self.assertRaises(ValueError):
            sim.verify(self.root, rows, fixture=False)
        (self.root / 'sim_evidence.jsonl').write_text('')
        with self.assertRaises(ValueError):
            sim.verify(self.root, rows, fixture=True)
        self.simulate(rows + [candidate(3300)])
        (self.root / 'sim_manifest.json').unlink()
        with self.assertRaises(ValueError):
            sim.verify(self.root, rows, fixture=True)

    def test_telecom_paired_evidence_and_loaded_module(self):
        row = candidate(1, domain='telecom', name='refuel_data', pre_sync_reference_reward=0)
        result, = self.simulate([row])
        self.assertEqual((result['sim_status'], result['sync_patch_required']), ('PASS', 1))
        entry = json.loads((self.root / 'sim_evidence.jsonl').read_text())
        variants = entry['variants']
        with self.assertRaisesRegex(ValueError, 'Incorrect τ² evaluator'):
            sim._assess(row, entry['meta'], variants, False)
        for name, pair in variants.items():
            pair['evaluator_sha256'] = apply_sync.ORIGINAL if name == 'original' else apply_sync.FIXED
            for k in ('reference', 'noop'):
                pair[k].update(agent_db_match=True, user_db_match=pair[k]['db_match'])
        variants['original']['reference']['responses_sha256'][0] = '1' * 64
        with self.assertRaisesRegex(ValueError, 'trajectory'):
            sim._assess(row, entry['meta'], variants, False)
        del variants['patched']
        with self.assertRaisesRegex(ValueError, 'Missing simulation'):
            sim._assess(row, entry['meta'], variants, False)

    def test_unexpected_reservation_id(self):
        spec = dict(actions=[dict(name='book_reservation', arguments={}),
                             dict(name='get_reservation_details', arguments={'reservation_id': 'new'})])
        pair = dict(reference=dict(responses_sha256=['a' * 64, 'b' * 64]), bookings=[
            dict(step=1, response_sha256='a' * 64, id_sha256=sim.digest('new'))])
        task = dict(evaluation_criteria=spec, db_path='synthetic.json')
        with patch.object(sim, 'load_db', return_value={'reservations': {}}):
            self.assertEqual(sim._check_bookings(task, pair), {'W_SIM_RESERVATION_ID'})
            pair['bookings'][0]['id_sha256'] = sim.digest('other')
            self.assertEqual(sim._check_bookings(task, pair), {'R_SIM_RESERVATION_ID'})

    def test_failed_worker_has_no_manifest_and_reuses_valid_checkpoints(self):
        rows = [candidate(1), candidate(2)]
        plan = sim._plan(rows, True)
        calls = []

        def run(upstream, jobs, patched, cache):
            calls.append([j['row_id'] for j in jobs])
            job = jobs[0]
            text = sim.encode(dict(row_id=job['row_id'], version=job['version'], result={'synthetic': True}))
            sim.atomic_write(Path(job['cache']), sim.encode(dict(text=text, sha256=sim.digest(text))))
            if len(jobs) > 1:
                raise RuntimeError('failed worker')

        with patch.dict(os.environ, {'V2_SIM_WORKERS': '1'}), patch.object(sim, 'ROOT', self.root), \
                patch.object(sim, '_version', return_value={}), \
                patch.object(sim, '_execute', side_effect=run):
            with self.assertRaises(RuntimeError):
                sim._run(self.root, plan, None)
            self.assertFalse((self.root / 'sim_manifest.json').exists())
            sim._run(self.root, plan, None)
            self.assertEqual(calls, [['rl:00001', 'rl:00002'], ['rl:00002']])


@unittest.skipUnless(os.environ.get('V2_LIVE_SIM') == '1', 'Set V2_LIVE_SIM=1 with verified RL data and τ²')
class LiveSimulatorTest(unittest.TestCase):
    def test_live(self):
        # Line 1 was outside V1's fixed candidates. These tests exercise the
        # simulator directly, without generating reviews or production decisions.
        rows = []
        for n, raw in records('rl'):
            if n in (1, 2, 10, 25, 40, 53, 611, 1350):
                task = json.loads(raw)
                rows.append(dict(row_id=f'rl:{n:05d}', raw=task, row_sha256=hashlib.sha256(raw).hexdigest(),
                                 db_sha256=MANIFEST['files'][task['db_path']]['sha256'],
                                 domain=task['user_scenario']['instructions']['domain']))
        with tempfile.TemporaryDirectory() as tmp:
            results = sim.simulate(Path(tmp), rows, fixture=False, upstream=None)
            self.assertEqual(results, sim.verify(Path(tmp), rows, fixture=False))
            self.assertEqual([r['row_id'] for r in results], [r['row_id'] for r in rows])
            self.assertEqual(results[1]['sync_patch_required'], 1)
            self.assertIn('W_SIM_RESERVATION_ID', results[3]['warnings'])
            self.assertIn('W_SIM_OMISSION_TOOL', results[3]['warnings'])
            self.assertIn('R_SIM_HANDOFF', results[4]['reasons'])
            self.assertIn('R_SIM_RETAIL_VARIANT', results[5]['reasons'])
            self.assertIn('R_SIM_RETAIL_OVERREFUND', results[6]['reasons'])
            self.assertIn('E_SIM_NOOP', results[7]['reasons'])
