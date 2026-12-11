"""Offline v1.4 tests. Fake Docker daemon; no actual container, remote or model calls."""
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from core import testing_v14 as t, workspace_v12 as w, security_v09 as sec, monitor
from core.task_manager import TaskManager
from core.api_server import Engine, Server
from test_monitor_v07 import FakeRuntime


class FakeDocker:
    def __init__(self):
        self.iid='sha256:'+'a'*64
        self.cid='b'*64
        self.created=[];self.started=[];self.cleaned=[];self.closed=False
        self.result={'code':0,'raw':b'Ran 1 test\nOK\n','truncated':False,'timeout':False,'incomplete':False}
        self.state={'Running':False,'Status':'exited','ExitCode':0,'OOMKilled':False}
        self.clean=True
    def image(self):return self.iid
    def create(self,rid,iid):self.created.append((rid,iid));return self.cid
    def start(self,cid,data):self.started.append((cid,data));return self.result
    def inspect(self,cid):return {'State':self.state}
    def cleanup(self,rid):self.cleaned.append(rid);return self.clean
    def close(self):self.closed=True

class TestingTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.db=TaskManager(self.root/'test.sqlite3');self.job=self.db.create('test QA',mode='engineering');self.docker=FakeDocker()
        self.save('src/mathutil.py','def add(a,b): return a+b\n')
        self.save('tests/test_mathutil.py','import unittest\nfrom src.mathutil import add\nclass TestAdd(unittest.TestCase):\n    def test_add(self): self.assertEqual(add(2,3),5)\n')
    def save(self,path,body,rev=0,job=None):
        with self.db.connect() as c:return w.save(c,job or self.job,path,body,rev)
    def preview(self,job=None):
        with self.db.connect() as c:return t.preview(c,job or self.job,self.docker)
    def approve(self,p=None,**overrides):
        p=p or self.preview();data={k:p[k] for k in ('snapshot_id','image_id','profile')};data.update(approved=True,ack_code_execution=True);data.update(overrides)
        with self.db.connect() as c:return t.create_run(c,self.job,data,self.docker)
    def result(self,rid):
        with self.db.connect() as c:return t.detail(c,self.job,rid)
    def execute(self,rid,iid,data):
        result=t.execute(self.docker,rid,iid,data)
        with self.db.connect() as c:t.finish(c,rid,*result)
        return self.result(rid)
    def test_preview_does_not_run_and_approved_snapshot(self):
        p=self.preview();self.assertEqual(len(p['files']),2);self.assertFalse(self.docker.created)
        rid,iid,data=self.approve(p);self.assertEqual(self.result(rid)['status'],'running');self.assertTrue(self.result(rid)['cleanup_pending'])
        result=self.execute(rid,iid,data);self.assertEqual(result['status'],'passed');self.assertFalse(result['cleanup_pending']);self.assertIn('OK',result['output']);self.assertEqual(len(self.docker.started),1)
        self.assertEqual(json.loads(self.docker.started[0][1]),[{'path':f['path'],'body':f['body']} for f in p['files']]);self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)
    def test_stale_file_and_image_approval(self):
        p=self.preview();self.save('src/mathutil.py','def add(a,b):return 0\n',1)
        with self.assertRaisesRegex(ValueError,'changed'):self.approve(p)
        p=self.preview();self.docker.iid='sha256:'+'c'*64
        with self.assertRaisesRegex(ValueError,'changed'):self.approve(p)
        with self.assertRaisesRegex(ValueError,'approval'):self.approve(approved=False)
        self.assertFalse(self.docker.created)
    def test_no_tests_and_project_isolation(self):
        other=self.db.create('other',mode='engineering');self.save('readme.md','no tests',job=other)
        with self.assertRaisesRegex(ValueError,'tests/test'):self.preview(other)
        rid,iid,data=self.approve();self.execute(rid,iid,data)
        with self.db.connect() as c:
            self.assertEqual(t.history(c,other)['runs'],[])
            with self.assertRaises(KeyError):t.detail(c,other,rid)
    def test_failure_timeout_resource_and_no_tests(self):
        for code,oom,status in [(1,False,'failed'),(3,False,'no_tests'),(137,True,'resource_limit'),(125,False,'error')]:
            self.docker.state.update(ExitCode=code,OOMKilled=oom);self.docker.result.update(code=code)
            self.assertEqual(self.execute(*self.approve())['status'],status)
        self.docker.result['timeout']=True
        self.assertEqual(self.execute(*self.approve())['status'],'timeout')
    def test_recovery_requires_explicit_cleanup(self):
        rid,iid,data=self.approve();self.db.recover();self.assertEqual(self.result(rid)['status'],'interrupted')
        with self.assertRaisesRegex(ValueError,'cleanup'):self.preview()
        self.docker.clean=False
        with self.db.connect() as c:
            with self.assertRaisesRegex(ValueError,'unconfirmed'):t.cleanup_run(c,self.job,rid,self.docker)
        self.docker.clean=True
        with self.db.connect() as c:self.assertTrue(t.cleanup_run(c,self.job,rid,self.docker))
        self.assertFalse(self.result(rid)['cleanup_pending']);self.assertTrue(self.preview())
    def test_cleanup_failure_blocks_new_runs(self):
        self.docker.clean=False;rid,iid,data=self.approve();r=self.execute(rid,iid,data);self.assertTrue(r['cleanup_pending'])
        with self.assertRaisesRegex(ValueError,'cleanup'):self.preview()
        self.assertIn('cleanup',r['output'])
    def test_output_and_policy_pause(self):
        self.assertIn('withheld',t.safe_output(('sk-'+'x'*40).encode()))
        self.assertNotIn('\x1b',t.safe_output(b'\x1b[31merror\x1b[0m'))
        self.assertIn('truncated',t.safe_output(b'x'*20000))
        with patch.object(sec,'load',return_value={'paused':True}):
            with self.assertRaisesRegex(ValueError,'paused'):self.preview()
        self.assertFalse(self.docker.created)
    def test_bounded_process_with_safe_fixture(self):
        r=t.bounded_process([sys.executable,'-c','print("x"*100000)'],os.environ.copy(),5)
        self.assertEqual(r['code'],0);self.assertTrue(r['truncated']);self.assertLessEqual(len(r['raw']),t.MAX_CAPTURE)
        r=t.bounded_process([sys.executable,'-c','import time;time.sleep(10)'],os.environ.copy(),0.1)
        self.assertTrue(r['timeout']);self.assertIsNotNone(r['code'])
    def test_bootstrap_known_fixture_no_tests_or_traversal(self):
        # Known benign fixture, isolated temporary directory; not a container integration test.
        script=t.BOOTSTRAP.replace("'/tmp/coreadx-project'",repr(str(self.root/'bootstrap')))
        p=self.preview();result=subprocess.run([sys.executable,'-I','-B','-c',script],input=t.payload(p['files']),capture_output=True,timeout=10)
        self.assertEqual(result.returncode,0,result.stderr.decode());self.assertIn(b'Ran 1 test',result.stderr)
        path=self.root/'bootstrap2';script=t.BOOTSTRAP.replace("'/tmp/coreadx-project'",repr(str(path)))
        r=subprocess.run([sys.executable,'-I','-B','-c',script],input=b'[{"path":"../escape.py","body":"pass"}]\n',capture_output=True,timeout=10)
        self.assertNotEqual(r.returncode,0);self.assertFalse((self.root/'escape.py').exists())
    def test_docker_create_flags_and_inspection(self):
        calls=[];iid=self.docker.iid;rid='a'*32;cid='b'*64
        cfg={'Privileged':False,'NetworkMode':'none','ReadonlyRootfs':True,'IpcMode':'none','Memory':268435456,'MemorySwap':268435456,'NanoCpus':1000000000,'PidsLimit':64,'CapDrop':['ALL'],'SecurityOpt':['no-new-privileges=true'],'Tmpfs':{'/tmp':'rw,nosuid,nodev,noexec,size=32m,mode=1777'}}
        row={'Image':iid,'Name':'/coreadx-test-'+rid,'Config':{'Labels':{t.LABEL:rid},'User':'65534:65534','Entrypoint':['python'],'Cmd':['-I','-B','-u','-c',t.BOOTSTRAP]},'HostConfig':cfg,'Mounts':[]}
        d=object.__new__(t.Docker)
        def checked(args,timeout=15):
            calls.append(args);return cid if args[:2]==['container','create'] else json.dumps([row])
        d.checked=checked
        self.assertEqual(d.create(rid,iid),cid)
        args=calls[0];self.assertIn('--pull=never',args);self.assertIn('--network=none',args);self.assertIn('--read-only',args);self.assertIn('--cap-drop=ALL',args);self.assertIn('--user=65534:65534',args);self.assertNotIn('--privileged',args);self.assertNotIn('--mount',args);self.assertNotIn('-v',args)
        row['HostConfig']['Binds']=['/host:/host']
        with self.assertRaisesRegex(ValueError,'isolation'):d.create(rid,iid)
    def test_http_approval_and_protected_history(self):
        eng=Engine(self.db,FakeRuntime)
        with Server(('127.0.0.1',0),eng) as server,patch('core.api_server.legacy_active',return_value=False),patch('core.testing_v14.Docker',return_value=self.docker):
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            def req(path,data=None,auth=True):
                headers={'Content-Type':'application/json'}
                if auth:headers['X-COREADX-Token']=server.token
                return json.loads(urlopen(Request(server.origin+path,data=json.dumps(data).encode() if data is not None else None,headers=headers),timeout=10).read())
            base='/api/jobs/'+self.job+'/tests'
            try:
                with self.assertRaises(HTTPError) as e:req(base,auth=False)
                self.assertEqual(e.exception.code,403)
                p=req(base+'/preview',{})
                data={k:p[k] for k in ('snapshot_id','image_id','profile')}
                with self.assertRaises(HTTPError) as e:req(base+'/run',data)
                self.assertEqual(e.exception.code,400);self.assertFalse(self.docker.started)
                data.update(approved=True,ack_code_execution=True);r=req(base+'/run',data)
                with eng.lock: worker=eng.active
                if worker:worker.join(5)
                self.assertEqual(req(base+'/'+r['id'])['status'],'passed')
                self.assertEqual(req('/api/health',auth=False)['testing_version'],t.VERSION)
            finally:server.shutdown();thread.join(5);eng.close()

if __name__=='__main__':unittest.main()
