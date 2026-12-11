"""Offline monitor regression tests. Never calls Hermes or the real DB."""
import asyncio
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import urlopen, Request
from urllib.error import HTTPError
from core import monitor
from core.task_manager import TaskManager
from core.api_server import Engine, Server


class FakeRuntime:
    agents = {a:{'role':a,'runtime_profile':'coreadx-'+a} for a in monitor.AGENTS}
    async def execute(self, agent, prompt, timeout):
        if 'Select one or two specialists' in prompt:
            return '[{"agent":"daniel","task":"Architecture"}]'
        return 'Fake output only'


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.db=TaskManager(Path(self.temp.name)/'test.sqlite3')

    def test_empty_and_historical_tasks(self):
        job=self.db.create('historical', mode='engineering')
        self.db.set_task(job,'olivia','completed',output='historical')
        m=monitor.summary(self.db)
        self.assertEqual(len(m['agents']),7)
        self.assertEqual(m['totals']['calls'],0)
        self.assertIsNone(m['agents'][0]['success_rate'])
        self.assertIsNone(m['agents'][1]['avg_success_ms'])
        self.assertEqual(m['agents'][1]['tasks_completed'],1)

    def test_standard_including_adrian(self):
        engine=Engine(self.db,FakeRuntime)
        job=self.db.create('design')
        asyncio.run(engine.plan(job))
        self.db.transition(job,('awaiting_approval',),'running','Test approved')
        asyncio.run(engine.run(job))
        m=monitor.summary(self.db)
        self.assertEqual(m['totals']['calls'],3)
        self.assertEqual(m['totals']['succeeded'],3)
        self.assertEqual(m['agents'][0]['calls'],2)
        self.assertEqual({r['phase'] for r in m['recent']},{'planning','specialist','final_review'})
        self.assertEqual(self.db.get(job)['status'],'completed')

    def test_stage_handoff_and_review(self):
        engine=Engine(self.db,FakeRuntime)
        job=self.db.create('engineering',mode='engineering')
        self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)
        for agent in (*monitor.AGENTS[1:],'adrian'):
            engine.check_stage(job,agent)
            self.db.transition(job,('awaiting_approval',),'running','Test approved')
            asyncio.run(engine.run(job))
        m=monitor.summary(self.db)
        self.assertEqual(m['totals']['succeeded'],7)
        self.assertEqual(self.db.get(job)['status'],'completed')
        self.assertTrue(all(a['calls']==1 for a in m['agents']))

    def test_failed_retry_and_redaction(self):
        job=self.db.create('retry')
        class Bad(FakeRuntime):
            async def execute(self,*args): raise TimeoutError('secret sentinel')
        with self.assertRaises(TimeoutError):
            asyncio.run(monitor.execute(self.db,Bad(),job,'adrian','planning','secret prompt',30))
        asyncio.run(monitor.execute(self.db,FakeRuntime(),job,'adrian','planning','secret prompt',30))
        m=monitor.summary(self.db)
        self.assertEqual(m['agents'][0]['success_rate'],50.0)
        self.assertEqual(m['totals']['failed'],1)
        self.assertEqual(m['recent'][1]['error_kind'],'Timeout')
        self.assertNotIn('secret',json.dumps(m))

    def test_recovery_does_not_invent_duration(self):
        job=self.db.create('interrupted')
        monitor.start(self.db,job,'adrian','planning')
        self.assertEqual(monitor.summary(self.db)['totals']['running'],1)
        self.assertGreaterEqual(monitor.summary(self.db)['live'][0]['elapsed_ms'],0)
        self.db.recover()
        m=monitor.summary(self.db)
        self.assertEqual(m['totals']['interrupted'],1)
        self.assertEqual(m['totals']['running'],0)
        self.assertIsNone(m['recent'][0]['elapsed_ms'])
        self.assertIsNone(m['agents'][0]['success_rate'])

    def test_cancelled_attempt(self):
        job=self.db.create('cancel')
        class Cancel(FakeRuntime):
            async def execute(self,*args): raise asyncio.CancelledError()
        with self.assertRaises(asyncio.CancelledError):
            asyncio.run(monitor.execute(self.db,Cancel(),job,'adrian','planning','data',30))
        self.assertEqual(monitor.summary(self.db)['totals']['interrupted'],1)

    def test_local_api_read_only_and_host_guard(self):
        engine=Engine(self.db,FakeRuntime)
        with Server(('127.0.0.1',0),engine) as server:
            thread=threading.Thread(target=server.serve_forever,daemon=True)
            thread.start()
            try:
                with urlopen(Request(server.origin+'/api/monitor',headers={'X-COREADX-Token':server.token}),timeout=3) as response:
                    self.assertEqual(json.load(response)['version'],'0.7.0')
                with patch('core.api_server.legacy_active',return_value=False):
                    with urlopen(server.origin+'/api/health',timeout=3) as response:
                        self.assertEqual(json.load(response)['monitor_version'],'0.7.0')
                with self.assertRaises(HTTPError) as e:
                    urlopen(Request(server.origin+'/api/monitor',headers={'Origin':'https://example.org'}),timeout=3)
                self.assertEqual(e.exception.code,403)
                self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)
            finally:
                server.shutdown();thread.join(3)


if __name__=='__main__':
    unittest.main()
