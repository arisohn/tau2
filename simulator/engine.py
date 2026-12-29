"""Use unmodified Sierra τ² Orchestrator and evaluate_simulation for deterministic actions."""
import ast
from collections import deque
from copy import deepcopy
from functools import lru_cache
import gc
import hashlib
import json
import os
from pathlib import Path
import sys

from source import ROOT, DATA
from evidence import require

UPSTREAM = ROOT/'work/tau2'
sys.path.insert(0,str(UPSTREAM/'src'))
os.environ['TAU2_DATA_DIR']=str(UPSTREAM/'data')
os.environ['LITELLM_LOCAL_MODEL_COST_MAP']='True'
os.environ['OPENBLAS_NUM_THREADS']='1'
os.environ['OMP_NUM_THREADS']='1'
from loguru import logger
logger.remove()
from tau2.evaluator.evaluator import EvaluationType, evaluate_simulation, registry
from tau2.orchestrator.orchestrator import Orchestrator
from tau2.data_model.message import AssistantMessage, ToolCall, ToolMessage, UserMessage
from tau2.data_model.tasks import Task
from tau2.domains.airline.data_model import FlightDB
from tau2.domains.retail.data_model import RetailDB
from tau2.domains.telecom.data_model import TelecomDB
from tau2.user.base import STOP
from tau2.utils import load_file

require(Path(sys.modules['tau2'].__file__).resolve()==UPSTREAM/'src/tau2/__init__.py','wrong package')
MODELS={'airline':FlightDB,'retail':RetailDB,'telecom':TelecomDB}
RUNTIME_WARNINGS=[]
def capture(message):
    text=message.record['message']
    if 'Error in golden actions' in text:
        RUNTIME_WARNINGS.append(text[:500])
logger.add(capture,level='WARNING')

@lru_cache(maxsize=9)
def snapshot(path):
    # Cache only parsed inputs. DB.load in the pinned version calls load_file then model_validate.
    return load_file(DATA/path)

class Factory:
    def __init__(self,kind,path):
        self.kind=kind
        self.path=path
        self.construct=registry.get_env_constructor(kind)
        self.instances=[]

    def __call__(self,solo_mode=False):
        db=MODELS[self.kind].model_validate(snapshot(self.path))
        obj=self.construct(db=db,solo_mode=solo_mode)
        if self.kind=='telecom':
            self.instances.append(obj)
        return obj

class Participant:
    """Emit the recorded calls in exact order on both sides, one call per turn."""
    def __init__(self,role,queue):
        self.role=role
        self.queue=queue

    def get_init_state(self,**kwargs):
        return None

    def set_seed(self,seed):
        self.seed=seed

    def is_stop(self,message):
        return False

    def generate_next_message(self,message,state):
        cls=UserMessage if self.role=='user' else AssistantMessage
        if self.queue and self.queue[0].requestor==self.role:
            a=self.queue.popleft()
            tc=ToolCall(id=a.action_id,name=a.name,arguments=deepcopy(a.arguments),requestor=a.requestor)
            return cls(role=self.role,tool_calls=[tc],cost=0.0),state
        text=STOP if self.role=='user' and not self.queue else 'Continue.'
        return cls(role=self.role,content=text,cost=0.0),state

def valid_calculation(text):
    require(len(text)<500,'expression length')
    for node in ast.walk(ast.parse(text,mode='eval')):
        require(isinstance(node,(ast.Expression,ast.BinOp,ast.UnaryOp,ast.Add,ast.Sub,ast.Mult,
                                 ast.Div,ast.UAdd,ast.USub,ast.Constant)),'unsafe expression')
        if isinstance(node,ast.Constant):
            require(type(node.value) in (int,float),'non-numeric expression')

def rollout(task,kind,path,actions):
    factory=Factory(kind,path)
    q=deque(actions)
    orchestrator=Orchestrator(domain=kind,agent=Participant('assistant',q),user=Participant('user',q),
                              environment=factory(),task=task,max_steps=200,seed=42)
    sim=orchestrator.run()
    Orchestrator.validate_message_history(sim.messages)
    calls=[t for m in sim.messages if isinstance(m,(AssistantMessage,UserMessage))
           for t in (m.tool_calls or [])]
    replies=[m for m in sim.messages if isinstance(m,ToolMessage)]
    require(not q and len(replies)==len(calls)==len(actions),'missing calls')
    errors=[]
    hashes=[]
    for i,(a,tc,tm) in enumerate(zip(actions,calls,replies,strict=True)):
        require(a.action_id==tc.id==tm.id and a.name==tc.name and a.arguments==tc.arguments
                and tc.requestor==a.requestor==tm.requestor,'call mismatch')
        if tm.error:
            errors.append(dict(step=i+1,name=tc.name,error=tm.content[:400]))
        hashes.append(hashlib.sha256(tm.content.encode()).hexdigest())
    info={'termination':sim.termination_reason.value,'calls':len(calls),'errors':errors,
          'responses_sha256':hashes}
    if kind=='retail' and actions:
        info['retail_observations']=[m.content if a.name in ('modify_pending_order_items','cancel_pending_order',
            'modify_pending_order_payment','modify_pending_order_address') else '' for m,a in zip(replies,actions)]
    del orchestrator
    factory.instances.clear()
    alias='audit_'+kind
    # Register the official domain constructor with our per-task db argument bound.
    registry.register_domain(factory,alias)
    RUNTIME_WARNINGS.clear()
    try:
        score=evaluate_simulation(simulation=sim,task=task,evaluation_type=EvaluationType.ALL,
                                  solo_mode=False,domain=alias)
    finally:
        del registry._domains[alias]
    info.update(reward=score.reward,breakdown={k.value:v for k,v in score.reward_breakdown.items()},
                db_match=score.db_check.db_match,assertions=[x.met for x in (score.env_assertions or [])],
                actions_match=[x.action_match for x in score.action_checks or []],
                gold_errors=list(RUNTIME_WARNINGS))
    if kind=='telecom':
        # Independent diagnostic performed AFTER the unmodified reward is recorded.
        pred,gold=factory.instances
        info.update(agent_db_match=pred.get_db_hash()==gold.get_db_hash(),
                    user_db_match=pred.get_user_db_hash()==gold.get_user_db_hash())
        gold.sync_tools()
        info['match_after_sync']=(pred.get_db_hash()==gold.get_db_hash() and
                                  pred.get_user_db_hash()==gold.get_user_db_hash())
    return info

def run_one(row):
    gc.disable()
    item=json.loads(row)
    kind=item['user_scenario']['instructions']['domain']
    item['evaluation_criteria']=json.loads(item['evaluation_criteria'])
    task=Task.model_validate(item)
    criteria=task.evaluation_criteria
    require(not criteria.communicate_info and not criteria.nl_assertions,'requires natural language')
    require(not task.initial_state or not task.initial_state.message_history,'unexpected history')
    for a in criteria.actions:
        if a.name=='calculate':
            valid_calculation(a.arguments['expression'])
    path=item['db_path']
    result=dict(task=task.id,domain=kind,db_path=path,
                basis=[k.value for k in criteria.reward_basis],
                explicit='reward_basis' in item['evaluation_criteria'],
                reference=rollout(task,kind,path,criteria.actions),
                noop=rollout(task,kind,path,[]))
    gc.collect(0)
    return result
