import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from core import monitor, security_v09 as sec
from core.api_server import Engine, Server
from core.task_manager import TaskManager
from test_monitor_v07 import FakeRuntime

class SecurityTests(unittest.TestCase):
    def setUp(self):
        cli = patch("runtime.hermes_adapter.find_cli", return_value="fake-hermes.exe")
        cli.start(); self.addCleanup(cli.stop)
        self.temp=tempfile.TemporaryDirectory(); self.addCleanup(self.temp.cleanup)
        root=Path(self.temp.name)
        self.policy=root/'policy.json'
        self.p=sec.load()
        self.write()
        ctx=patch.object(sec,'POLICY_PATH',self.policy);ctx.start();self.addCleanup(ctx.stop)
        self.db=TaskManager(root/'test.sqlite3')

    def write(self,**changes):
        self.p.update(changes);self.policy.write_text(json.dumps(self.p),encoding='utf-8')

    def test_strict_blocks_hermes(self):
        self.write(mode='direct-text-only')
        with self.assertRaises(sec.PolicyError): sec.require_provider('hermes')
        sec.require_provider('openai')
        self.assertNotIn('hermes',sec.status()['effective_providers'])

    def test_invalid_and_missing_policy(self):
        self.policy.write_text('{bad')
        self.assertFalse(sec.status()['valid'])
        with self.assertRaises(sec.PolicyError): sec.require_provider('hermes')
        self.policy.unlink()
        with self.assertRaises(sec.PolicyError): sec.require_provider('openai')

    def test_pause_prevents_calls(self):
        job=self.db.create('design')
        self.write(paused=True)
        with self.assertRaises(sec.PolicyError): asyncio.run(monitor.execute(self.db,FakeRuntime(),job,'adrian','planning','plan',30))
        self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)

    def test_quota_persisted(self):
        self.write(max_calls_per_job=1)
        job=self.db.create('design')
        asyncio.run(monitor.execute(self.db,FakeRuntime(),job,'adrian','planning','plan',30))
        reopened=TaskManager(self.db.path)
        with self.assertRaises(sec.PolicyError): asyncio.run(monitor.execute(reopened,FakeRuntime(),job,'adrian','planning','plan',30))
        self.assertEqual(monitor.summary(reopened)['totals']['calls'],1)

    def test_credentials_not_saved(self):
        secret='sk-'+'x'*40
        with self.assertRaises(sec.PolicyError): self.db.create(secret)
        with self.assertRaises(sec.PolicyError): self.db.add_knowledge({'title':'test','category':'example','body':secret})
        self.assertFalse(self.db.list());self.assertFalse(self.db.search_knowledge(''))
        with patch.dict('os.environ',{'COREADX_OPENAI_API_KEY':'example-sentinel-key'}):
            with self.assertRaises(sec.PolicyError): sec.scan('example-sentinel-key')

    def test_prompt_output_guard(self):
        self.write(max_prompt_chars=1000,max_output_chars=1000)
        job=self.db.create('design')
        with self.assertRaises(sec.PolicyError): asyncio.run(monitor.execute(self.db,FakeRuntime(),job,'adrian','planning','x'*1001,30))
        class Oversize(FakeRuntime):
            async def execute(self,*args): return 'x'*1001
        with self.assertRaises(sec.PolicyError): asyncio.run(monitor.execute(self.db,Oversize(),job,'adrian','planning','plan',30))
        m=monitor.summary(self.db)
        self.assertEqual(m['totals']['calls'],1);self.assertEqual(m['recent'][0]['error_kind'],'Policy rejection')

    def test_api_read_token_and_risk_ack(self):
        engine=Engine(self.db,FakeRuntime)
        with Server(('127.0.0.1',0),engine) as server,patch('core.api_server.legacy_active',return_value=False):
            t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
            def req(path,body=None,token=True):
                headers={'X-COREADX-Token':server.token} if token else {}
                if body is not None: headers['Content-Type']='application/json'
                r=Request(server.origin+path,data=json.dumps(body).encode() if body is not None else None,headers=headers)
                with urlopen(r,timeout=3) as res: return json.load(res)
            try:
                with self.assertRaises(HTTPError) as e: req('/api/jobs',token=False)
                self.assertEqual(e.exception.code,403)
                self.assertEqual(req('/api/jobs'),[])
                self.assertEqual(req('/api/security',token=False)['version'],'0.9.0')
                with self.assertRaises(HTTPError) as e: req('/api/jobs',{'request':'design'})
                self.assertEqual(e.exception.code,400)
                job=req('/api/jobs',{'request':'design','mode':'engineering'})['id']
                with self.assertRaises(HTTPError) as e: req('/api/jobs/'+job+'/run',{'approved':True,'expected_stage':'olivia'})
                self.assertEqual(e.exception.code,400)
                self.assertEqual(self.db.get(job)['status'],'awaiting_approval')
                self.write(mode='direct-text-only')
                with self.assertRaises(HTTPError) as e: req('/api/jobs/'+job+'/run',{'approved':True,'expected_stage':'olivia','hermes_risk_ack':True})
                self.assertEqual(e.exception.code,400)
                self.assertEqual(self.db.get(job)['status'],'awaiting_approval')
            finally: server.shutdown();t.join(3);engine.close()

if __name__=='__main__': unittest.main()
