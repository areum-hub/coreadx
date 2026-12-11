"""Offline stability tests: mock Windows exit codes, no real AI calls."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch
from runtime import async_hermes_adapter as a
from core import monitor, security_v09 as sec
from core.api_server import Engine
from core.task_manager import TaskManager
from test_monitor_v07 import FakeRuntime

class Process:
    pid=12345
    def __init__(self, code, out=b'', err=b''):
        self.returncode=code; self.out=out; self.err=err
    async def communicate(self): return self.out,self.err

class StabilityTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        policy=self.root/'policy.json'
        policy.write_text(json.dumps({'mode':'compatibility','paused':False,'allowed_providers':['hermes','openai','ollama'],'max_calls_per_job':12,'max_prompt_chars':150000,'max_output_chars':200000}))
        for target, value in [('runtime.async_hermes_adapter.ROOT', self.root),('core.security_v09.POLICY_PATH',policy)]:
            p=patch(target,value);p.start();self.addCleanup(p.stop)
        self.db=TaskManager(self.root/'test.sqlite3')
        self.adapter=object.__new__(a.AsyncHermesAdapter)
        self.adapter.cli='fake-hermes.exe'; self.adapter.agents=FakeRuntime.agents
    def call(self, proc):
        with patch.object(a.asyncio,'create_subprocess_exec',new=AsyncMock(return_value=proc)) as launch:
            result=asyncio.run(self.adapter.execute('olivia','private prompt',5))
            self.assertEqual(launch.call_args.kwargs['stdin'],asyncio.subprocess.DEVNULL)
            return result
    def records(self):
        return [json.loads(line) for line in (self.root/'logs/hermes_runtime_rc2.jsonl').read_text().splitlines()]
    def test_windows_flags(self):
        self.assertEqual(a.process_options(True)['creationflags'],0x08000200)
        self.assertEqual(a.process_options(False),{'start_new_session':True})
    def test_control_exit_signed_unsigned(self):
        for code in (3221225786,-1073741510):
            with self.assertRaises(a.HermesInterrupted): self.call(Process(code,err=b'KeyboardInterrupt'))
        self.assertTrue(all(x['status']=='interrupted' and x['exit_hex']=='0xC000013A' for x in self.records()))
    def test_stderr_no_secrets(self):
        secret=b'private prompt sk-'+b'x'*40
        with self.assertRaisesRegex(RuntimeError,'Rate limit or quota'):
            self.call(Process(1,err=b'HTTP 429 '+secret))
        data=(self.root/'logs/hermes_runtime_rc2.jsonl').read_bytes()
        self.assertNotIn(secret,data);self.assertNotIn(b'private prompt',data)
        self.assertEqual(self.records()[0]['stderr_category'],'Rate limit or quota')
    def test_success_and_empty(self):
        self.assertEqual(self.call(Process(0,b'hello')), 'hello')
        with self.assertRaisesRegex(RuntimeError,'empty response'):self.call(Process(0,err=b'unknown option'))
        self.assertEqual([x['status'] for x in self.records()],['succeeded','failed'])
    def test_workflow_interrupted_then_resume(self):
        job=self.db.create('design',mode='engineering')
        self.db.set_task(job,'olivia','completed',output='preserved')
        self.db.transition(job,('awaiting_approval',),'running','approved')
        class Interrupt(FakeRuntime):
            async def execute(self,*args): raise a.HermesInterrupted('Windows control exit')
        engine=Engine(self.db,Interrupt)
        engine.work(engine.run,job)
        state=self.db.get(job)
        self.assertEqual(state['status'],'interrupted'); self.assertEqual(state['tasks'][0]['output'],'preserved')
        self.assertEqual(state['tasks'][1]['status'],'interrupted')
        self.assertEqual(monitor.summary(self.db)['recent'][0]['status'],'interrupted')
        engine.runtime_factory=FakeRuntime
        self.db.transition(job,('interrupted',),'running','approved retry')
        engine.work(engine.run,job)
        state=self.db.get(job)
        self.assertEqual(state['status'],'awaiting_approval');self.assertEqual(state['tasks'][0]['output'],'preserved');self.assertEqual(state['tasks'][1]['status'],'completed')
    def test_planning_can_retry(self):
        job=self.db.create('design')
        class Interrupt(FakeRuntime):
            async def execute(self,*args): raise a.HermesInterrupted('Windows control exit')
        engine=Engine(self.db,Interrupt)
        engine.work(engine.plan,job)
        self.assertEqual(self.db.get(job)['status'],'planning_failed')
        self.assertEqual(monitor.summary(self.db)['recent'][0]['status'],'interrupted')
        engine.runtime_factory=FakeRuntime
        self.db.transition(job,('planning_failed',),'planning','approved retry')
        engine.work(engine.plan,job)
        self.assertEqual(self.db.get(job)['status'],'awaiting_approval')
    def test_launch_error(self):
        with patch.object(a.asyncio,'create_subprocess_exec',new=AsyncMock(side_effect=OSError(2,'sensitive path'))):
            with self.assertRaisesRegex(RuntimeError,'launch failed'):
                asyncio.run(self.adapter.execute('olivia','private prompt',5))
        self.assertNotIn('sensitive path',json.dumps(self.records()))
    def test_timeout_cleanup(self):
        class Hang(Process):
            async def communicate(self):
                await asyncio.sleep(100)
        proc=Hang(None)
        async def stop(p, io):
            p.returncode=1;io.cancel();await asyncio.gather(io,return_exceptions=True);return True
        with patch.object(a.asyncio,'create_subprocess_exec',new=AsyncMock(return_value=proc)),patch.object(a,'stop_request',side_effect=stop) as cleanup:
            with self.assertRaises(TimeoutError): asyncio.run(self.adapter.execute('olivia','private prompt',0.01))
            cleanup.assert_awaited_once()
        self.assertEqual(self.records()[0]['category'],'Timeout')

if __name__=='__main__': unittest.main()
