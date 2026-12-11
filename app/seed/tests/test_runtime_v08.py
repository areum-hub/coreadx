"""Offline regression tests: no real AI provider or live user database."""
import asyncio
import json
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from core import monitor
from core.task_manager import TaskManager
from core.api_server import Engine, Server
from runtime import provider

AGENTS = {a: {'name':a.capitalize(), 'role':'Role '+a, 'runtime_profile':'coreadx-'+a} for a in provider.AGENTS}
OPENAI = {'provider':'openai','model':'test-model'}
OLLAMA = {'provider':'ollama','model':'test-local:8b'}

def response(text):
    return {'status':'completed','output':[{'type':'message','role':'assistant','content':[{'type':'output_text','text':text}]}]}

class RuntimeTests(unittest.TestCase):
    def setUp(self):
        cli = patch("runtime.hermes_adapter.find_cli", return_value="fake-hermes.exe")
        cli.start(); self.addCleanup(cli.stop)
        t=tempfile.TemporaryDirectory(); self.addCleanup(t.cleanup)
        self.db=TaskManager(Path(t.name)/'test.sqlite3')
        env=patch.dict(os.environ,{'COREADX_OPENAI_MODEL':'test-model','COREADX_OPENAI_API_KEY':'test-secret','COREADX_OLLAMA_MODEL':'test-local:8b'},clear=False)
        env.start(); self.addCleanup(env.stop)
        a=patch('runtime.provider.read_agents',return_value=AGENTS); a.start();self.addCleanup(a.stop)
    def test_options_no_secret(self):
        options=provider.configured_options()
        self.assertTrue(all(x['ready'] for x in options))
        self.assertNotIn('test-secret',json.dumps(options))
        with patch.dict(os.environ,{'COREADX_OPENAI_API_KEY':''}):
            self.assertFalse(provider.configured_options()[1]['ready'])
            with self.assertRaises(ValueError): provider.build(OPENAI)
    def test_openai_request_no_tools(self):
        calls=[]
        def transport(p,path,payload,timeout,key):
            calls.append((p,path,payload,timeout,key));return response('answer')
        rt=provider.DirectTextRuntime(OPENAI,transport)
        self.assertEqual(asyncio.run(rt.execute('adrian','project')), 'answer')
        p,path,payload,_,key=calls[0]
        self.assertEqual((p,path,key),('openai','/v1/responses','test-secret'))
        self.assertFalse(payload['store']);self.assertEqual(payload['tools'],[])
        self.assertIn('Adrian',payload['instructions']);self.assertNotIn('test-secret',json.dumps(payload))
    def test_ollama_request_no_key(self):
        def transport(p,path,payload,timeout,key):
            self.assertEqual((p,path,key),('ollama','/v1/chat/completions',None))
            self.assertNotIn('tools',payload);self.assertFalse(payload['stream'])
            return {'choices':[{'finish_reason':'stop','message':{'content':'local'}}]}
        rt=provider.DirectTextRuntime(OLLAMA,transport)
        self.assertEqual(asyncio.run(rt.execute('grace','review')), 'local')
        with self.assertRaises(ValueError): provider.normalize({'provider':'ollama','model':'a:cloud'})
    def test_reject_incomplete_or_tool_response(self):
        with self.assertRaises(RuntimeError): provider.response_text('openai',{'status':'incomplete','output':[]})
        with self.assertRaises(RuntimeError): provider.response_text('openai',{'status':'completed','output':[{'type':'function_call'}]})
        with self.assertRaises(RuntimeError): provider.response_text('ollama',{'choices':[{'finish_reason':'stop','message':{'tool_calls':[{}],'content':'x'}}]})
    def test_persist_legacy_and_no_fallback(self):
        historical=self.db.create('historic')
        with self.db.connect() as c: c.execute('DELETE FROM job_runtime WHERE job_id=?',(historical,))
        self.assertEqual(self.db.get(historical)['runtime'],provider.HERMES)
        engine=Engine(self.db)
        with patch('core.api_server.legacy_active',return_value=False):
            job=engine.start('create','design',mode='engineering',binding=OPENAI)
            self.assertEqual(self.db.get(job)['runtime'],OPENAI)
            with patch.dict(os.environ,{'COREADX_OPENAI_MODEL':'different'}):
                with self.assertRaises(ValueError): engine.start('run',job,expected_stage='olivia')
            self.assertEqual(self.db.get(job)['status'],'awaiting_approval')
    def test_standard_plan_execute_and_monitor(self):
        seen=[]
        def transport(p,path,payload,timeout,key):
            seen.append((p,payload['model'],payload['input']))
            if 'Select one or two specialists' in payload['input']:
                return response('[{"agent":"daniel","task":"Design"}]')
            return response('proposal only')
        rt=provider.DirectTextRuntime(OPENAI,transport)
        job=self.db.create('design',binding=OPENAI)
        with patch('runtime.provider.build',return_value=rt):
            engine=Engine(self.db)
            asyncio.run(engine.plan(job)); self.db.transition(job,('awaiting_approval',),'running','approved')
            asyncio.run(engine.run(job))
        self.assertEqual(len(seen),3)
        self.assertEqual(self.db.get(job)['status'],'completed')
        self.assertTrue(all(x['provider']=='openai' for x in monitor.summary(self.db)['recent']))
    def test_api_explicit_approval_and_runtime_binding(self):
        engine=Engine(self.db)
        with Server(('127.0.0.1',0),engine) as server, patch('core.api_server.legacy_active',return_value=False):
            t=threading.Thread(target=server.serve_forever,daemon=True);t.start()
            def post(path,body):
                req=Request(server.origin+path,data=json.dumps(body).encode(),headers={'Content-Type':'application/json','X-COREADX-Token':server.token})
                with urlopen(req,timeout=3) as res: return json.load(res)
            try:
                with urlopen(server.origin+'/api/runtimes',timeout=3) as res:
                    self.assertNotIn('test-secret',json.dumps(json.load(res)))
                data={'request':'design','mode':'engineering','runtime':OPENAI}
                with self.assertRaises(HTTPError) as err: post('/api/jobs',data)
                self.assertEqual(err.exception.code,400)
                job=post('/api/jobs',{**data,'runtime_approved':True})['id']
                with self.assertRaises(HTTPError) as err:
                    post('/api/jobs/'+job+'/run',{'approved':True,'expected_stage':'olivia','runtime':OLLAMA,'runtime_approved':True})
                self.assertEqual(err.exception.code,400)
                self.assertEqual(self.db.get(job)['runtime'],OPENAI)
            finally: server.shutdown();t.join(3)

if __name__=='__main__': unittest.main()
