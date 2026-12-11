"""Local dependency planning and approval tests; no network model or Docker calls."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from core import delegation_v16 as d, collaboration, monitor, security_v09 as sec
from core.api_server import Engine, Server
from core.task_manager import TaskManager
from runtime.async_hermes_adapter import HermesInterrupted
from test_monitor_v07 import FakeRuntime


def task(agent,deps=(),priority=2):
    return {'agent':agent,'task':'Propose '+agent,'depends_on':list(deps),'priority':priority}

PLAN=[task('grace',['ethan'],1),task('ethan',['daniel'],1),task('daniel',[],3),task('chloe',[],2)]
ORDER=['chloe','daniel','ethan','grace']

class DelegationTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name);self.db=TaskManager(self.root/'test.sqlite3')
        self.job=self.db.create('Design a sample module',mode='delegation')
        self.calls=[];self.plan=PLAN;self.fail=None
        owner=self
        class Runtime(FakeRuntime):
            async def execute(self,agent,prompt,timeout):
                owner.calls.append((agent,prompt))
                if owner.fail==agent: raise HermesInterrupted('simulated interruption')
                if agent=='adrian' and 'Decompose the request' in prompt: return json.dumps(owner.plan)
                return 'RESULT_'+agent
        self.engine=Engine(self.db,Runtime)

    def plan_job(self):
        self.engine.work(self.engine.plan,self.job)
        job=self.db.get(self.job);self.assertEqual(job['status'],'awaiting_approval');return job

    def step(self):
        job=self.db.get(self.job);agent=d.next_agent(job)
        self.engine.check_stage(self.job,agent,collaboration.revision(job,agent),job['delegation']['sha256'])
        self.db.transition(self.job,('awaiting_approval','interrupted','failed'),'running','test approval')
        self.engine.work(self.engine.run,self.job)
        return self.db.get(self.job)

    def test_topological_priority_deterministic(self):
        self.assertEqual([t['agent'] for t in d.normalize(PLAN)],ORDER)
        self.assertEqual(d.normalize(PLAN),d.normalize(list(reversed(PLAN))))

    def test_reject_cycles_unknown_duplicate_and_invalid_priority(self):
        invalid=[[],[task('adrian')],[task('daniel'),task('daniel')],[task('daniel',['ethan'])],
                 [task('daniel',['ethan']),task('ethan',['daniel'])],[task('daniel',['daniel'])],
                 [task('daniel',[],True)],[task('daniel',[],4)],[task('ethan',['daniel','daniel']),task('daniel')],
                 [{**task('daniel'),'extra':True}],[{**task('daniel'),'task':'sk-'+'a'*40}]]
        for bad in invalid:
            with self.subTest(bad=bad),self.assertRaises(ValueError):d.normalize(bad)

    def test_plan_persisted_no_auto_execute(self):
        job=self.plan_job();self.assertEqual([t['agent'] for t in job['tasks']],ORDER)
        self.assertEqual(len(self.calls),1)
        self.assertIn('Aggregate call metrics',self.calls[0][1])
        self.assertEqual(TaskManager(self.db.path).get(self.job)['delegation'],job['delegation'])
        self.assertEqual(self.db.list()[0]['mode'],'delegation')
        self.assertTrue(all(t['status']=='pending' for t in job['tasks']))
        with self.assertRaises(ValueError):self.db.set_plan(self.job,PLAN)

    def test_invalid_plan_not_saved_and_retry(self):
        self.plan=[task('daniel',['ethan']),task('ethan',['daniel'])]
        self.engine.work(self.engine.plan,self.job)
        job=self.db.get(self.job);self.assertEqual(job['status'],'planning_failed');self.assertIsNone(job['delegation']);self.assertEqual(job['tasks'],[])
        self.db.transition(self.job,('planning_failed',),'planning','test retry');self.plan=PLAN;self.plan_job()

    def test_approval_digest_and_notes(self):
        job=self.plan_job();digest=job['delegation']['sha256']
        for stage,sha in [('daniel',digest),('chloe','wrong'),('chloe',None)]:
            with self.assertRaises(ValueError):self.engine.check_stage(self.job,stage,0,sha)
        with self.assertRaises(ValueError):self.db.add_collaboration_note(self.job,'daniel','not next')
        n=self.db.add_collaboration_note(self.job,'chloe','approved clarification')
        with self.assertRaises(ValueError):self.engine.check_stage(self.job,'chloe',0,digest)
        self.engine.check_stage(self.job,'chloe',n['id'],digest)
        self.step();self.assertIn('approved clarification',self.calls[-1][1])

    def test_dependency_context_and_final_review(self):
        self.plan_job()
        for i,a in enumerate(ORDER):
            state=self.step();self.assertEqual(state['status'],'awaiting_approval');self.assertEqual(len(self.calls),i+2)
            self.assertEqual(self.calls[-1][0],a)
        self.assertNotIn('RESULT_chloe',self.calls[2][1]);self.assertIn('RESULT_daniel',self.calls[3][1]);self.assertNotIn('RESULT_chloe',self.calls[3][1]);self.assertIn('RESULT_ethan',self.calls[4][1]);self.assertNotIn('RESULT_daniel',self.calls[4][1])
        self.assertEqual(self.step()['status'],'completed')
        for a in ORDER:self.assertIn('RESULT_'+a,self.calls[-1][1])

    def test_interruption_resume_and_restart(self):
        self.plan_job();self.step();self.fail='daniel';job=self.step();self.assertEqual(job['status'],'interrupted')
        self.assertEqual(job['tasks'][0]['output'],'RESULT_chloe')
        self.db=TaskManager(self.db.path);self.engine.db=self.db;self.fail=None
        job=self.step();self.assertEqual(job['tasks'][1]['status'],'completed');self.assertEqual(sum(a=='chloe' for a,_ in self.calls),1)

    def test_budget_before_model_call(self):
        p=sec.load();p['max_calls_per_job']=2
        with patch.object(sec,'load',return_value=p):self.engine.work(self.engine.plan,self.job)
        self.assertEqual(self.calls,[]);self.assertEqual(self.db.get(self.job)['status'],'planning_failed')
        self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)

    def test_http_requires_approval_and_plan_hash(self):
        engine=self.engine
        with Server(('127.0.0.1',0),engine) as server,patch('core.api_server.legacy_active',return_value=False),patch('runtime.provider.require_configured',side_effect=lambda b:b):
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def req(path,data=None,auth=True):
                headers={'Content-Type':'application/json'}
                if auth:headers['X-COREADX-Token']=server.token
                with urlopen(Request(server.origin+path,data=json.dumps(data).encode() if data is not None else None,headers=headers),timeout=5) as res:return json.load(res)
            try:
                body={'request':'Test','mode':'delegation'}
                for auth in (False,True):
                    with self.assertRaises(HTTPError) as e:req('/api/jobs',body,auth)
                    self.assertEqual(e.exception.code,403 if not auth else 400)
                self.assertEqual(self.calls,[])
                jid=req('/api/jobs',{**body,'hermes_risk_ack':True})['id']
                worker=engine.active
                if worker:worker.join(5)
                state=req('/api/jobs/'+jid);sha=state['delegation']['sha256']
                approval={'approved':True,'hermes_risk_ack':True,'expected_stage':'chloe','expected_notes_revision':0}
                with self.assertRaises(HTTPError) as e:req('/api/jobs/'+jid+'/run',approval)
                self.assertEqual(e.exception.code,400);self.assertEqual(len(self.calls),1)
                req('/api/jobs/'+jid+'/run',{**approval,'expected_plan_sha256':sha})
                worker=engine.active
                if worker:worker.join(5)
                self.assertEqual(req('/api/jobs/'+jid)['tasks'][0]['status'],'completed')
                self.assertEqual(req('/api/health',auth=False)['delegation_version'],'1.6.0')
            finally:server.shutdown();thread.join(5);engine.close()

if __name__=='__main__':unittest.main()
