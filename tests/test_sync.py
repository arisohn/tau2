from collections import Counter
from copy import deepcopy
import unittest

from source import ROOT, DATA
from simulator import apply_sync, sync_checks
from simulator.run import digest, encode
from simulator.sync_run import cases


class PatchTests(unittest.TestCase):
    def test_unknown_source_is_rejected(self):
        with self.assertRaises(ValueError):
            apply_sync.patched(b'not the expected evaluator')

    def test_exact_one_line_and_idempotent(self):
        source = ROOT/'work/tau2'/apply_sync.TARGET
        if not source.is_file():
            self.skipTest('Requires downloaded reference runtime')
        original = source.read_bytes()
        fixed = apply_sync.patched(original)
        self.assertEqual(fixed.count(apply_sync.ADDITION), 1)
        self.assertEqual(fixed.replace(apply_sync.ADDITION, b''), original)
        self.assertEqual(apply_sync.patched(fixed),fixed)


@unittest.skipUnless((DATA/'tau2_rl_train.jsonl').exists(), 'requires verified RL inputs')
class ReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = sync_checks.load()
        cls.meta,cls.raw,cls.old = next(j for j in cases() if j[2]['rl_reason']=='R_SIM_SYNC')
        cls.example = cls.runs[cls.meta['row_id']][1]

    def check_invalid(self,entry):
        with self.assertRaises(ValueError):
            sync_checks.verify_entry(entry,self.meta,self.raw,self.old,self.example['original']['result'],
                                     digest(encode(entry['patched']['result'])))

    def test_retests_and_regression(self):
        groups = Counter()
        controls = Counter()
        for old, entry, _ in self.runs.values():
            a = entry['original']['result']
            b = entry['patched']['result']
            self.assertEqual(a['basis'],b['basis'])
            self.assertEqual(b['reference']['reward'],1)
            self.assertEqual(b['noop']['reward'],0)
            self.assertEqual(entry['patched']['reference']['differences'],[])
            groups[old['rl_decision'],a['reference']['reward']] += 1
            controls.update((o['name'],o['arm']['reward']) for o in entry['omissions'])
        self.assertEqual(groups,{('HOLD',0):136,('USE',1):118})
        self.assertEqual(controls,{('enable_roaming',0):84, ('refuel_data',0):96,
                                    ('transfer_to_human_agents',0):13})

    def test_alternate_criteria_rejected(self):
        entry = deepcopy(self.example)
        entry['patched']['result']['basis']=['ENV_ASSERTION']
        self.check_invalid(entry)

    def test_changed_predicted_state_rejected(self):
        entry = deepcopy(self.example)
        entry['patched']['noop']['predicted_user']='a'*64
        self.check_invalid(entry)

    def test_missing_omission_rejected(self):
        entry = deepcopy(self.example)
        entry['omissions'].pop()
        self.check_invalid(entry)

    def test_overly_permissive_reward_rejected(self):
        entry = deepcopy(self.example)
        entry['omissions'][0]['arm']['reward']=1
        self.check_invalid(entry)

    def test_altered_trajectory_rejected(self):
        entry = deepcopy(self.example)
        entry['patched']['result']['reference']['responses_sha256'][0]='b'*64
        self.check_invalid(entry)

    def test_missing_row_rejected(self):
        with self.assertRaises(ValueError):
            sync_checks.inspect_runs(sync_checks.LOG.read_text().splitlines()[:-1])
