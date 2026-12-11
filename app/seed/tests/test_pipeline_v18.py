"""Offline tests: actual local Git, fake Docker and GitHub; no model requests."""
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from core import pipeline_v18 as p, workspace_v12 as w, testing_v14 as t, repair_v17 as r, git_review_v13 as g
from core.task_manager import TaskManager
from core.api_server import Engine,Server
from test_testing_v14 import FakeDocker
from test_git_v13 import FakeGitHub
from test_monitor_v07 import FakeRuntime

@unittest.skipUnless(shutil.which('git'),'Git required')
class PipelineTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.db=TaskManager(self.root/'db.sqlite3');self.job=self.db.create('Test a module',mode='engineering');self.docker=FakeDocker()
        self.db.finish(self.job,'completed',report='Text-only design complete')
    def state(self,job=None):
        with self.db.connect() as c:return p.inspect(c,job or self.job)
    def save(self,body='def add(a,b): return a+b\n',revision=0):
        with self.db.connect() as c:return w.save(c,self.job,'src/mathutil.py',body,revision)
    def files(self):
        self.save()
        with self.db.connect() as c:w.save(c,self.job,'tests/test_mathutil.py','import unittest\nfrom src.mathutil import add\nclass Test(unittest.TestCase):\n    def test_add(self): self.assertEqual(add(2,3),5)\n',0)
    def record_test(self,status='passed',clean=True,job=None):
        job=job or self.job
        with self.db.connect() as c:
            preview=t.preview(c,job,self.docker);rid,iid,payload=t.create_run(c,job,{**preview,'approved':True,'ack_code_execution':True},self.docker)
            t.finish(c,rid,status,15,0 if status=='passed' else 1,'OK' if status=='passed' else 'AssertionError',clean)
            return rid
    def approved(self):
        with self.db.connect() as c:rev=p.release_review(c,self.root,self.job)
        return {'approved':True,'snapshot_id':rev['snapshot_id'],'test_id':rev['test_id'],'review_id':rev['git']['review_id'],'message':'Reviewed','note':'Review and test evidence checked'}
    def commit(self,data=None):
        with self.db.connect() as c:return p.commit(c,self.root,self.job,data or self.approved())
    def test_state_sequence(self):
        self.assertEqual(self.state()['stage'],'workspace');self.files();self.assertEqual(self.state()['stage'],'test_required');self.record_test('failed');self.assertEqual(self.state()['stage'],'repair_required')
        with self.db.connect() as c:
            preview=r.preview(c,self.job,self.state()['latest_test']['id'],'src/mathutil.py');rid,_=r.create(c,self.job,{**preview,'approved':True});r.finish(c,self.job,rid,'def add(a,b): return (a+b)\n')
        self.assertEqual(self.state()['stage'],'repair_review')
        with self.db.connect() as c:
            proposal=r.detail(c,self.job,rid);r.apply(c,self.job,rid,{**proposal,'approved':True})
        self.assertEqual(self.state()['stage'],'test_required');self.record_test();self.assertEqual(self.state()['stage'],'review_required');self.assertTrue(self.state()['passed'])
    def test_untested_or_stale_commit_denied(self):
        self.files();
        with self.assertRaisesRegex(ValueError,'fresh test'):self.commit({'approved':True})
        self.record_test();d=self.approved();self.save('def add(a,b): return 0\n',1)
        with self.assertRaisesRegex(ValueError,'fresh test'):self.commit(d)
        self.assertFalse(self.state()['exact_test'])
    def test_new_failure_invalidates_previous_pass(self):
        self.files();self.record_test();d=self.approved();self.record_test('failed')
        with self.assertRaises(ValueError):self.commit(d)
        self.assertEqual(self.state()['stage'],'repair_required')
    def test_approval_and_stale_review(self):
        self.files();self.record_test();d=self.approved()
        for diff in ({'approved':False},{'test_id':'bad'},{'snapshot_id':'bad'},{'review_id':'bad'}):
            with self.subTest(diff=diff),self.assertRaises(ValueError):self.commit({**d,**diff})
        self.assertTrue(self.commit(d)['new_commit']);self.assertEqual(len(self.state()['release_records']),1)
        with self.assertRaises(ValueError):self.commit(d)
    def test_existing_commit_certification_and_new_test(self):
        self.files();self.record_test();a=self.commit();self.record_test();d=self.approved();b=self.commit(d);self.assertFalse(b['new_commit']);self.assertEqual(a['sha'],b['sha']);self.assertNotEqual(a['test_id'],b['test_id'])
        self.assertEqual(TaskManager(self.db.path).get(self.job)['report'],'Text-only design complete')
    def test_cleanup_blocks_release(self):
        self.files();self.record_test(clean=False);self.assertEqual(self.state()['stage'],'cleanup_required')
        with self.assertRaises(ValueError):self.commit({'approved':True})
    def test_incomplete_project_blocks_release(self):
        self.files();self.record_test();self.db.finish(self.job,'interrupted');self.assertEqual(self.state()['stage'],'planning')
        with self.assertRaises(ValueError):self.commit({'approved':True})
    def test_remote_gate_and_mock_draft(self):
        self.files();self.record_test();d=self.approved();gh=FakeGitHub()
        with self.db.connect() as c:
            # An existing ordinary Git commit is not automatically a verified pipeline release.
            sha=g.commit(c,self.root,self.job,d)['sha']
            with self.assertRaisesRegex(ValueError,'release record'):p.remote(c,self.root,self.job,'preview',{**d,'local_sha':sha,'repo':'owner/repo'})
        self.assertFalse(gh.calls);result=self.commit();d={**self.approved(),'local_sha':result['sha'],'repo':'owner/repo','ack_external':True}
        with patch.object(g,'GitHub',return_value=gh),self.db.connect() as c:
            dest=p.remote(c,self.root,self.job,'preview',d);out=p.remote(c,self.root,self.job,'publish',{**d,'approval_id':dest['approval_id']});pr=p.remote(c,self.root,self.job,'pr',{**d,'title':'Reviewed snapshot'})
            self.assertEqual(out['local_sha'],result['sha']);self.assertEqual(pr['number'],7)
        self.record_test('failed');before=len(gh.calls)
        with patch.object(g,'GitHub',return_value=gh),self.db.connect() as c:
            with self.assertRaises(ValueError):p.remote(c,self.root,self.job,'publish',{**d,'approval_id':dest['approval_id']})
        self.assertEqual(len(gh.calls),before)
    def test_http_access_and_commit(self):
        self.files();self.record_test();engine=Engine(self.db,FakeRuntime)
        with Server(('127.0.0.1',0),engine) as server,patch('core.api_server.legacy_active',return_value=False),patch('core.api_server.ROOT',self.root):
            th=threading.Thread(target=server.serve_forever,daemon=True);th.start();route='/api/jobs/'+self.job+'/pipeline'
            def req(path,data=None,auth=True):
                headers={'Content-Type':'application/json'}
                if auth:headers['X-COREADX-Token']=server.token
                return json.loads(urlopen(Request(server.origin+path,data=json.dumps(data).encode() if data is not None else None,headers=headers),timeout=10).read())
            try:
                with self.assertRaises(HTTPError) as e:req(route,auth=False)
                self.assertEqual(e.exception.code,403);self.assertEqual(req(route)['stage'],'review_required')
                self.assertEqual(req('/api/health',auth=False)['pipeline_version'],p.VERSION)
                d=self.approved();engine.active=object()
                with self.assertRaises(HTTPError) as e:req(route+'/commit',d)
                self.assertEqual(e.exception.code,400);engine.active=None
                out=req(route+'/commit',d);self.assertEqual(req(route+'/review',{})['verified_release']['local_sha'],out['sha'])
            finally:engine.active=None;server.shutdown();th.join(3);engine.close()
