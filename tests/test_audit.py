import io
import os
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from contextlib import redirect_stdout

import decision
import review
from checks import sft_labels, sft_target, sft_observation, duplicates, rl_scenario
from evidence import validate
from export_selected import public_message

class TestCoverage(unittest.TestCase):
    def test_labels(self):
        for a,b,expected in [(1,1,[]),(0,1,['E_LABEL_CONFLICT']),(1,0,['E_LABEL_CONFLICT']),
                             (0,0,['E_LABEL_NEGATIVE']),(True,1,['E_LABEL_SCHEMA'])]:
            self.assertEqual(sft_labels.check({'metadata':{'correct':a,'reward':b}}),expected)

    def test_semantic(self):
        self.assertEqual(decision.semantic('P','U'),'DISAGREE')
        self.assertEqual(decision.semantic('P','P','X'),'X')
        self.assertEqual(decision.grade(['W_TRACE_POSITIONAL']),'USE')
        self.assertEqual(decision.grade(['E_ANY','R_ANY']),'EXCLUDE')
        self.assertEqual(decision.grade(['W_A','R_CODEX_U']),'HOLD')

    def test_eligible_duplicate_preferred(self):
        rows=[dict(split='sft',line=n,row_id=str(n),priority=p,input_sha256='x',target_sha256='y',checks={})
              for n,p in [(1,2),(3,0),(2,0)]]
        duplicates.evaluate(rows)
        self.assertEqual([r['duplicate_of'] for r in rows],['2','2',''])
        self.assertEqual(rows[0]['checks']['duplicates'],['E_DUPLICATE'])

    def test_observation(self):
        v={'product_id':'A','variants':{'1':{'price':5,'options':{'size':'S'}}}}
        o={'items':[{'product_id':p,'item_id':str(i+1),'price':3,'options':{'color':'red'}}
                    for i,p in enumerate(('A','B'))]}
        h=[{'role':'tool','name':k,'content':json.dumps(v)} for k,v in
           [('get_product_details',v),('modify_pending_order_items',o)]]
        self.assertEqual(sft_observation.check({'messages':h}),['R_OBSERVATION_CLONE','R_OBSERVATION_VARIANT'])

    def test_no_hidden_label(self):
        self.assertIn('E_TARGET_FORMAT',sft_target.check({'messages':[],'answer':{'role':'assistant','thinking':'text'}}))
        self.assertEqual(public_message({'role':'assistant','content':'ok','thinking':'x','reasoning':'x'}),
                         {'role':'assistant','content':'ok'})
        self.assertIn('E_SCENARIO_INPUT',rl_scenario.check({'id':'airline_1'}))

    def test_incomplete_primary_rejected(self):
        row=dict(split='sft',line=1,code='P',note='',worker='w',packet_sha256='0'*64,job=1)
        with self.assertRaises(ValueError): validate('primary',[row])
        with self.assertRaises(ValueError): validate('primary',[row,row])
        with self.assertRaises(ValueError): review.parse('sft',{'d1':[3,5]},['d1 P'])
        with self.assertRaises(ValueError): review.parse('sft',{'d1':[3,5]},['d1 PX'])
        with self.assertRaises(ValueError): review.parse('rl',{'r1':[1]},['1 P ok'])
        with self.assertRaises(ValueError): review.parse('rl',{'r1':[1]},['1 P credible','1 P duplicate'])

    def test_restart_expiry_reassignment(self):
        with tempfile.TemporaryDirectory() as d,patch.object(review,'DB',Path(d)/'state.sqlite'),redirect_stdout(io.StringIO()):
            review.register('sft',[('first',{'d1':[1]}),('second',{'d2':[2]})])
            c=review.connect()
            review.claim(c,'a')
            review.claim(c,'b')
            review.save(c,'a',1,['d1 P'])
            c.close()
            review.register('sft',[('first',{'d1':[1]}),('second',{'d2':[2]})])
            c=review.connect()
            c.execute('update jobs set deadline=0 where done=0')
            review.claim(c,'c')
            self.assertEqual(c.execute('select worker,done from jobs order by id').fetchall(),[('a',1),('c',0)])
            with self.assertRaises(ValueError): review.save(c,'b',2,['d2 P'])
            c.rollback()
            review.save(c,'c',2,['d2 U','2 Unclear authorization'])
            self.assertEqual(c.execute('select count(*) from labels').fetchone()[0],2)
            c.close()

    def test_corrupt_static_cache_is_not_reused(self):
        import scan
        from hashlib import sha256
        with tempfile.TemporaryDirectory() as d:
            c=scan.db(Path(d)/'test.sqlite')
            h=sha256(b'{}').hexdigest()
            c.executemany('insert into audited values(?,?,?,?,?,?)',
                          [('v','sft',1,'input','{}',h),('v','sft',2,'input','broken',h)])
            self.assertEqual(dict(scan.verified_cache(c,'v','sft')),{1:'input'})
            self.assertEqual(dict(scan.verified_cache(c,'v2','sft')),{})
            c.close()

    def test_same_worker_blind_review_is_blocked(self):
        with tempfile.TemporaryDirectory() as d,patch.object(review,'DB',Path(d)/'test.sqlite'),redirect_stdout(io.StringIO()):
            review.register('rl',[('fixture',{'r1':[1]})])
            c=review.connect()
            c.execute("insert into forbidden select digest,'first' from jobs")
            review.claim(c,'first')
            self.assertIsNone(c.execute('select worker from jobs').fetchone()[0])
            review.claim(c,'second')
            self.assertEqual(c.execute('select worker from jobs').fetchone()[0],'second')
            c.close()
