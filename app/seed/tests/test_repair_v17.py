import tempfile, unittest
from unittest.mock import patch
from pathlib import Path
from core.task_manager import TaskManager
from core import repair_v17 as r, workspace_v12 as w, testing_v14 as t
from core.api_server import Engine
from test_monitor_v07 import FakeRuntime
from test_testing_v14 import FakeDocker

class RepairTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        self.db=TaskManager(Path(tmp.name)/'db.sqlite3'); self.job=self.db.create('Fix addition',mode='engineering')
        with self.db.connect() as c:
            w.save(c,self.job,'src/mathutil.py','def add(a,b): return a-b\n',0)
            w.save(c,self.job,'tests/test_mathutil.py','import unittest\n',0)
            docker=FakeDocker(); p=t.preview(c,self.job,docker)
            self.run,_,_=t.create_run(c,self.job,{**p,'approved':True,'ack_code_execution':True},docker)
            t.finish(c,self.run,'failed',12,1,'AssertionError: -1 != 5',True)
    def preview(self,c): return r.preview(c,self.job,self.run,'src/mathutil.py')
    def proposed(self,c):
        p=self.preview(c); rid,_=r.create(c,self.job,{**p,'approved':True});r.finish(c,self.job,rid,'def add(a,b): return a+b\n');return r.detail(c,self.job,rid)
    def test_apply_and_history(self):
        with self.db.connect() as c:
            p=self.proposed(c); self.assertIn('return a+b',p['diff']); self.assertEqual(w.read(c,self.job,p['path'])['revision'],1)
            result=r.apply(c,self.job,p['id'],{**p,'approved':True});self.assertEqual(result['status'],'applied');self.assertEqual(w.read(c,self.job,p['path'],1)['body'],'def add(a,b): return a-b\n'); self.assertEqual(w.read(c,self.job,p['path'])['revision'],2)
            with self.assertRaises(ValueError):r.apply(c,self.job,p['id'],{**p,'approved':True})
    def test_approval_and_test_file(self):
        with self.db.connect() as c:
            p=self.preview(c)
            with self.assertRaises(ValueError):r.create(c,self.job,{**p,'approved':False})
            with self.assertRaises(ValueError):r.create(c,self.job,{**p,'approved':True,'approval_hash':'wrong'})
            with self.assertRaises(ValueError):r.preview(c,self.job,self.run,'tests/test_mathutil.py')
    def test_stale_snapshot(self):
        with self.db.connect() as c:
            p=self.proposed(c);w.save(c,self.job,'docs/note.md','changed',0)
            with self.assertRaisesRegex(ValueError,'stale'):r.apply(c,self.job,p['id'],{**p,'approved':True})
            with self.assertRaisesRegex(ValueError,'changed'):self.preview(c)
    def test_bad_output(self):
        with self.db.connect() as c:
            p=self.preview(c);rid,_=r.create(c,self.job,{**p,'approved':True})
            with self.assertRaises(ValueError):r.finish(c,self.job,rid,'def bad(')
            with self.assertRaises(ValueError):r.finish(c,self.job,rid,'def add(a,b): return a-b\n')
    def test_recovery_and_scope(self):
        with self.db.connect() as c:
            p=self.preview(c);rid,_=r.create(c,self.job,{**p,'approved':True})
        self.db.recover()
        other=self.db.create('Other',mode='engineering')
        with self.db.connect() as c:
            self.assertEqual(r.detail(c,self.job,rid)['status'],'interrupted')
            with self.assertRaises(KeyError):r.detail(c,other,rid)
    def test_cleanup_gate(self):
        with self.db.connect() as c:
            c.execute('UPDATE test_runs_v14 SET cleanup_pending=1 WHERE id=?',(self.run,))
            with self.assertRaisesRegex(ValueError,'cleanup'):self.preview(c)
    def test_engine_mock(self):
        class Runtime(FakeRuntime):
            async def execute(self,agent,prompt,timeout):
                assert agent=='ethan' and 'AssertionError' in prompt
                return 'def add(a,b): return a+b\n'
        self.addCleanup(patch.stopall)
        patch('runtime.provider.require_configured',side_effect=lambda b:b).start()
        engine=Engine(self.db,Runtime)
        p=engine.repair_action(self.job,'preview',{'run_id':self.run,'path':'src/mathutil.py'})
        with self.assertRaises(ValueError):engine.repair_action(self.job,'generate',{**p,'approved':True})
        result=engine.repair_action(self.job,'generate',{**p,'approved':True,'hermes_risk_ack':True})
        worker=engine.active
        if worker: worker.join(10)
        with self.db.connect() as c:
            proposal=r.detail(c,self.job,result['id']);self.assertEqual(proposal['status'],'proposed',proposal.get('error'))
            self.assertEqual(w.read(c,self.job,p['path'])['revision'],1)
        engine.repair_action(self.job,'apply',{'repair_id':result['id'],'proposal_hash':proposal['proposal_hash'],'approved':True})
