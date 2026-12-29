import json
import sqlite3
import unittest
from unittest.mock import patch

from decision import grade
from simulator import rewards
from simulator.run import completed, digest
from simulator.rewards import check, validate_item, project, apply


class RewardTests(unittest.TestCase):
    def setUp(self):
        self.meta=dict(row_id='rl:00001',source_id='telecom_1',domain='telecom',db_path='snapshot')
        self.raw=dict(evaluation_criteria=json.dumps(dict(actions=[{}],env_assertions=[{}])))
        self.a=dict(termination='user_stop',reward=1.,calls=1,errors=[],gold_errors=[],
                    db_match=True,actions_match=[True],assertions=[True],
                    breakdown={'DB':1.,'COMMUNICATE':1.},responses_sha256=['0'*64])
        self.b=dict(termination='user_stop',reward=0.,calls=0,errors=[],gold_errors=[],
                    db_match=False,actions_match=[False],assertions=[False],
                    breakdown={'DB':0.,'COMMUNICATE':1.},responses_sha256=[])
        self.result=dict(domain='telecom',task='telecom_1',db_path='snapshot',reference=self.a,
                         noop=self.b,explicit=False,basis=['DB','COMMUNICATE'])

    def validate(self):
        return validate_item(dict(meta=self.meta,result=self.result),self.meta,json.dumps(self.raw))

    def test_reward_separation(self):
        task=self.validate()
        codes=check(task,self.result)
        self.assertEqual(grade(codes),'USE')
        self.assertEqual(project((self.result,codes,{},'abc'))['reward_delta'],1)
        self.b.update(reward=1.,db_match=True,breakdown=self.a['breakdown'])
        self.assertEqual(grade(check(task,self.result)),'EXCLUDE')
        self.assertIn('E_SIM_NOOP',check(task,self.result))

    def test_sync_diagnostic_cannot_change_score(self):
        self.a.update(db_match=False,agent_db_match=True,user_db_match=False,
                      match_after_sync=True,reward=0.,breakdown=self.b['breakdown'])
        flags=check(self.validate(),self.result)
        self.assertIn('R_SIM_SYNC',flags)
        view=project((self.result,flags,dict(reference=1,noop=0),'abc'))
        self.assertEqual((view['sim_status'],view['reference_reward'],view['probe_assertion_reward']),('HOLD',0,1))

    def test_error_inside_gold_prevents_use(self):
        self.a['gold_errors']=['gold error']
        self.assertEqual(grade(check(self.validate(),self.result)),'HOLD')

    def test_missing_call_or_early_termination_rejected(self):
        self.a['calls']=0
        with self.assertRaises(ValueError): self.validate()
        self.a.update(calls=1,termination='max_steps')
        with self.assertRaises(ValueError): self.validate()

    def test_changed_basis_or_inconsistent_score_rejected(self):
        self.a['reward']=0.
        with self.assertRaises(ValueError): self.validate()
        self.a['reward']=1.
        self.result['basis']=['ENV_ASSERTION']
        with self.assertRaises(ValueError): self.validate()

    def test_changed_selection_rejected(self):
        with patch.object(rewards,'load',return_value={'rl:00001':None}):
            with self.assertRaises(ValueError): apply([])

    def test_invalid_checkpoints_not_reused(self):
        c=sqlite3.connect(':memory:')
        c.execute('create table runs(version,row_id,result,checksum)')
        c.executemany('insert into runs values(?,?,?,?)',
                      [('a',1,'{}',digest('{}')),('a',2,'{}','bad'),('b',3,'{}',digest('{}'))])
        self.assertEqual(completed(c,'a'),{1:{}})
        c.close()

    def test_release_uses_pass_only(self):
        rows=[dict(split='rl',domain='telecom',row_id=k,source_id='telecom_1',db_path='snapshot',rl_use=1,
                   rl_decision='USE',checks={},warnings='',python_files='decision.py') for k in ('a','b','c')]
        simulated={key:(self.result,flags,{},'abc') for key,flags in
                   [('a',[]),('b',['R_SIM_HANDOFF']),('c',['E_SIM_NOOP'])]}
        with patch.object(rewards,'load',return_value=simulated):
            apply(rows)
        self.assertEqual([r['rl_use'] for r in rows],[1,0,0])
        self.assertEqual([r['previous_rl_use'] for r in rows],[1,1,1])
        self.assertEqual([r['rl_decision'] for r in rows],['USE','HOLD','EXCLUDE'])

    def test_frozen_runs(self):
        if not rewards.MANIFEST.exists():
            self.skipTest('Awaiting all simulator results')
        scores=rewards.load()
        self.assertEqual(len(scores),1344)
        self.assertEqual(sum(v[0]['reference']['calls'] for v in scores.values()),8921)
        self.assertEqual(sum(v[0]['noop']['calls'] for v in scores.values()),0)
        self.assertEqual(sum('handoff' in v[2] for v in scores.values()),28)
        self.assertEqual(sum('reference' in v[2] for v in scores.values()),195)
        for item,flags,_,_ in scores.values():
            if grade(flags)=='USE':
                self.assertEqual((item['reference']['reward'],item['noop']['reward']),(1.,0.))
                self.assertTrue(all(item['reference']['assertions']))
                self.assertFalse(item['reference']['errors'])
