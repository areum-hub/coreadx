"""Memory retrieval tests: local fixtures only, no external model or real user data."""
import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
from core import memory_v15 as m, workspace_v12 as w, monitor
from core.api_server import Engine, Server
from core.task_manager import TaskManager
from test_monitor_v07 import FakeRuntime

class MemoryTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.db=TaskManager(Path(tmp.name)/'test.sqlite3')
        self.source=self.db.create('Source project',mode='engineering')
        self.other=self.db.create('Other project',mode='engineering')
        self.db.add_knowledge({'title':'SQLite workflow','category':'Engineering','body':'SQLite transaction and database integrity rules.'})
        self.db.add_knowledge({'title':'데이터베이스 복구','category':'운영','body':'데이터베이스 백업과 복구 절차를 검증한다.'})
        self.save(self.source,'src/core.py','SQLite task transaction implementation.')
        self.save(self.other,'src/private.py','SQLite other-project-only confidential sentinel.')

    def save(self,job,path,body,revision=0):
        with self.db.connect() as c:
            c.execute('BEGIN IMMEDIATE');return w.save(c,job,path,body,revision)

    def preview(self,query,source=None):
        with self.db.connect() as c:
            c.execute('BEGIN');return m.preview(c,query,source)

    def approve(self,p):
        return {'approved':True,'digest':p['digest'],'source_job':p['source_job']}

    def test_local_korean_and_english(self):
        p=self.preview('데이터베이스 복구방법')
        self.assertTrue(any('데이터베이스' in i['title'] for i in p['items']))
        p=self.preview('SQLite transaction',self.source)
        self.assertTrue(any(i['kind']=='workspace' for i in p['items']))
        self.assertEqual(len(p['digest']),64)
        self.assertEqual(p,self.preview('SQLite transaction',self.source))
        self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)

    def test_scope_and_unknown_project(self):
        a=self.preview('SQLite transaction')
        self.assertTrue(all(i['kind']=='knowledge' for i in a['items']))
        b=self.preview('SQLite confidential sentinel',self.source)
        self.assertNotIn('other-project-only',json.dumps(b))
        self.assertTrue(all(i['source_job'] in (None,self.source) for i in b['items']))
        with self.assertRaises(ValueError): self.preview('SQLite','a'*32)

    def test_completed_outputs_and_tests(self):
        self.db.set_task(self.source,'olivia','completed',output='unittest diagnostic fixture traceback for SQLite')
        self.db.set_task(self.source,'chloe','failed',output='excluded failed output')
        with self.db.connect() as c:
            c.execute("INSERT INTO test_runs_v14 (id,job_id,snapshot_id,manifest,image_id,profile,status,started_at,output,cleanup_pending) VALUES (?,?,?,?,?,?,?,?,?,?)",('a'*32,self.source,'b'*64,'[]','sha256:'+'c'*64,'python-unittest','failed','2026-01-01','unittest diagnostic fixture failure',0))
        p=self.preview('unittest diagnostic fixture',self.source)
        self.assertTrue({'agent','test'}.issubset({i['kind'] for i in p['items']}))
        self.assertNotIn('excluded failed output',json.dumps(p))

    def test_credential_screen_and_caps(self):
        self.db.set_task(self.source,'olivia','completed',output='SQLite credential hidden sk-'+'x'*50)
        p=self.preview('SQLite credential',self.source)
        self.assertNotIn('sk-',json.dumps(p))
        for i in range(10): self.db.add_knowledge({'title':f'SQLite {i}','category':'test','body':'SQLite '+('transaction '*130)})
        p=self.preview('SQLite transaction',self.source)
        self.assertLessEqual(len(p['items']),5)
        self.assertTrue(all(len(i['body'])<=1000 for i in p['items']))
        self.assertTrue(all(len(i['source_sha256'])==64 for i in p['items']))

    def test_approval_and_stale_rollback(self):
        query='SQLite task transaction'; p=self.preview(query,self.source)
        before=len(self.db.list())
        with self.assertRaises(ValueError): self.db.create(query,mode='engineering',memory_approval={'digest':p['digest'],'source_job':self.source})
        self.save(self.source,'src/core.py','SQLite task transaction revision 2',1)
        with self.assertRaisesRegex(ValueError,'changed'): self.db.create(query,mode='engineering',memory_approval=self.approve(p))
        self.assertEqual(len(self.db.list()),before)
        self.assertEqual(self.db.get(self.source)['memory'],[])

    def test_snapshot_and_runtime_context(self):
        query='SQLite task transaction'; p=self.preview(query,self.source)
        job=self.db.create(query,mode='engineering',memory_approval=self.approve(p))
        self.save(self.source,'src/core.py','SQLite changed after approval',1)
        self.assertEqual(self.db.get(job)['memory'],p['items'])
        self.assertEqual(TaskManager(self.db.path).get(job)['memory'],p['items'])
        seen=[]
        class Runtime(FakeRuntime):
            async def execute(self,agent,prompt,timeout):
                seen.append(prompt);return 'Mock answer'
        self.db.transition(job,('awaiting_approval',),'running','test only')
        asyncio.run(Engine(self.db,Runtime).run(job))
        self.assertIn('Founder-approved retrieved references',seen[0])
        self.assertIn('SQLite task transaction implementation.',seen[0])
        self.assertNotIn('changed after approval',seen[0])
        self.assertNotIn('other-project-only',seen[0])

    def test_no_match_and_unapproved(self):
        p=self.preview('zzzzqqqq',self.source);self.assertEqual(p['items'],[])
        with self.assertRaises(ValueError):self.db.create('zzzzqqqq',mode='engineering',memory_approval=self.approve(p))
        j=self.db.create('ordinary project',mode='engineering');self.assertEqual(self.db.get(j)['memory'],[])

    def test_http_auth_and_approval(self):
        eng=Engine(self.db,FakeRuntime)
        with Server(('127.0.0.1',0),eng) as server,patch('core.api_server.legacy_active',return_value=False),patch('runtime.provider.require_configured',side_effect=lambda binding:binding):
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def req(path,data=None,auth=True):
                headers={'Content-Type':'application/json'}
                if auth: headers['X-COREADX-Token']=server.token
                return json.loads(urlopen(Request(server.origin+path,data=json.dumps(data).encode() if data is not None else None,headers=headers),timeout=10).read())
            try:
                query='SQLite task transaction'; data={'query':query,'source_job':self.source}
                with self.assertRaises(HTTPError) as e:req('/api/memory/preview',data,False)
                self.assertEqual(e.exception.code,403)
                p=req('/api/memory/preview',data)
                self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)
                job=req('/api/jobs',{'request':query,'mode':'engineering','memory_approval':self.approve(p)})['id']
                self.assertEqual(req('/api/jobs/'+job)['memory'],p['items'])
                self.assertEqual(req('/api/health',auth=False)['memory_version'],'1.5.0')
            finally:server.shutdown();thread.join(5);eng.close()

if __name__=='__main__':unittest.main()
