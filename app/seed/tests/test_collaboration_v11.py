"""Offline collaboration tests; no real agents or user DB."""
import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from core import collaboration, monitor, workflow
from core.task_manager import TaskManager
from core.api_server import Engine, Server
from test_monitor_v07 import FakeRuntime


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.db=TaskManager(Path(temp.name)/'test.sqlite3')
        self.job=self.db.create('engineering',mode='engineering')
        self.engine=Engine(self.db,FakeRuntime)

    def test_notes_are_local_and_persist(self):
        note=self.db.add_collaboration_note(self.job,'olivia','Clarify acceptance criteria')
        self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)
        self.assertEqual(TaskManager(self.db.path).get(self.job)['collaboration_notes'],[note])
        self.assertEqual(collaboration.view(self.db.get(self.job))['notes_revision'],note['id'])

    def test_stage_and_limits(self):
        for recipient,body in [('daniel','wrong stage'),('olivia',''),('olivia','x'*1201),('olivia','sk-'+'x'*40)]:
            with self.assertRaises(ValueError): self.db.add_collaboration_note(self.job,recipient,body)
        for i in range(3): self.db.add_collaboration_note(self.job,'olivia',str(i))
        with self.assertRaises(ValueError): self.db.add_collaboration_note(self.job,'olivia','fourth')
        self.db.transition(self.job,('awaiting_approval',),'running','approved')
        with self.assertRaises(ValueError): self.db.add_collaboration_note(self.job,'olivia','late')

    def test_standard_not_supported(self):
        standard=self.db.create('standard')
        with self.assertRaises(ValueError): self.db.add_collaboration_note(standard,'olivia','note')
        with self.assertRaises(ValueError): collaboration.view(self.db.get(standard))

    def test_revision_required(self):
        self.engine.check_stage(self.job,'olivia')
        first=self.db.add_collaboration_note(self.job,'olivia','first')
        with self.assertRaises(ValueError): self.engine.check_stage(self.job,'olivia')
        self.engine.check_stage(self.job,'olivia',first['id'])
        second=self.db.add_collaboration_note(self.job,'olivia','second')
        with self.assertRaises(ValueError): self.engine.check_stage(self.job,'olivia',first['id'])
        self.engine.check_stage(self.job,'olivia',second['id'])

    def test_real_saved_handoff_and_stage_scoped_prompt(self):
        calls=[]
        class Capture(FakeRuntime):
            async def execute(self,agent,prompt,timeout):
                calls.append((agent,prompt)); return 'Olivia output '+('a'*4000) if agent=='olivia' else 'Design output'
        engine=Engine(self.db,Capture)
        self.db.add_collaboration_note(self.job,'olivia','Olivia-private-note')
        self.db.transition(self.job,('awaiting_approval',),'running','approved')
        asyncio.run(engine.run(self.job))
        self.assertIn('Olivia-private-note',calls[0][1]);self.assertEqual(len(calls),1)
        stage=collaboration.view(self.db.get(self.job))['stages'][0]
        self.assertEqual(stage['recipient'],'chloe');self.assertTrue(stage['truncated']);self.assertEqual(len(stage['handoff']),workflow.MAX_HANDOFF)
        self.db.add_collaboration_note(self.job,'chloe','Chloe-specific-note')
        self.db.transition(self.job,('awaiting_approval',),'running','approved')
        asyncio.run(engine.run(self.job))
        self.assertIn('Olivia output',calls[1][1]);self.assertIn('Chloe-specific-note',calls[1][1]);self.assertNotIn('Olivia-private-note',calls[1][1])

    def test_retry_and_project_isolation(self):
        self.db.add_collaboration_note(self.job,'olivia','retry input')
        other=self.db.create('other',mode='engineering')
        self.assertEqual(self.db.get(other)['collaboration_notes'],[])
        self.db.set_task(self.job,'olivia','failed',error='test')
        self.db.finish(self.job,'failed',error='test')
        self.db.add_collaboration_note(self.job,'olivia','retry clarification')
        self.assertIn('retry clarification',collaboration.prompt_context(self.db.get(self.job),'olivia'))
        self.assertEqual(collaboration.view(self.db.get(self.job))['next_agent'],'olivia')

    def test_final_review_notes(self):
        for stage in workflow.STAGES: self.db.set_task(self.job,stage[0],'completed',output='approved')
        self.db.add_collaboration_note(self.job,'adrian','Review residual risk')
        calls=[]
        class Capture(FakeRuntime):
            async def execute(self,agent,prompt,timeout): calls.append((agent,prompt));return 'final review'
        self.db.transition(self.job,('awaiting_approval',),'running','approved')
        asyncio.run(Engine(self.db,Capture).run(self.job))
        self.assertEqual(calls[0][0],'adrian');self.assertIn('Review residual risk',calls[0][1]);self.assertEqual(self.db.get(self.job)['status'],'completed')
        self.assertFalse(collaboration.view(self.db.get(self.job))['can_add_note'])

    def test_api_token_and_approval_revision(self):
        engine=self.engine
        with Server(('127.0.0.1',0),engine) as server,patch('core.api_server.legacy_active',return_value=False),patch('runtime.provider.require_configured',side_effect=lambda binding:binding):
            t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
            path='/api/jobs/'+self.job+'/collaboration'
            def req(path,body=None,token=True):
                headers={'X-COREADX-Token':server.token} if token else {}
                if body is not None: headers['Content-Type']='application/json'
                with urlopen(Request(server.origin+path,data=json.dumps(body).encode() if body is not None else None,headers=headers),timeout=3) as res:return json.load(res)
            try:
                for body in (None,{'recipient':'olivia','body':'note'}):
                    with self.assertRaises(HTTPError) as e:req(path,body,False)
                    self.assertEqual(e.exception.code,403)
                note=req(path,{'recipient':'olivia','body':'note'})
                self.assertEqual(req(path)['notes_revision'],note['id'])
                self.assertEqual(req('/api/health',token=False)['collaboration_version'],'1.1.0')
                approval={'approved':True,'expected_stage':'olivia','hermes_risk_ack':True}
                with self.assertRaises(HTTPError) as e:req('/api/jobs/'+self.job+'/run',approval)
                self.assertEqual(e.exception.code,400)
                self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)
                req('/api/jobs/'+self.job+'/run',{**approval,'expected_notes_revision':note['id']})
                engine.close()
                self.assertEqual(self.db.get(self.job)['tasks'][0]['status'],'completed')
            finally:server.shutdown();t.join(3);engine.close()

if __name__=='__main__': unittest.main()
