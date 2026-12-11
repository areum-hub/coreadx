"""Offline workspace tests, isolated SQLite and filesystem, no real model calls."""
import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from core import workspace_v12 as w, monitor
from core.task_manager import TaskManager
from core.api_server import Engine, Server
from test_monitor_v07 import FakeRuntime

class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.db=TaskManager(self.root/'test.sqlite3')
        self.job=self.db.create('workspace test',mode='engineering')
        self.engine=Engine(self.db,FakeRuntime)

    def save(self,path,body,rev=0,job=None):
        with self.db.connect() as c:
            c.execute('BEGIN IMMEDIATE')
            return w.save(c,job or self.job,path,body,rev)

    def test_revisions_and_restore(self):
        self.save('docs/readme.md','first')
        second=self.save('docs/readme.md','second',1)
        self.assertEqual(second['revision'],2)
        with self.db.connect() as c:
            first=w.read(c,self.job,'docs/readme.md',1)
            self.assertEqual(first['body'],'first')
            self.assertEqual(first['current_revision'],2)
        third=self.save('docs/readme.md',first['body'],2)
        self.assertEqual(third['revision'],3)
        self.assertEqual(len(third['history']),3)
        with TaskManager(self.db.path).connect() as c:
            self.assertEqual(w.read(c,self.job,'docs/readme.md')['body'],'first')
        self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)

    def test_stale_and_case_conflicts(self):
        self.save('src/Main.py','x=1')
        for path,rev in [('src/Main.py',0),('SRC/main.py',1),('src/Main.py/child.md',0),('SRC/other.py',0)]:
            with self.assertRaises(ValueError):self.save(path,'x=2',rev)
        self.assertEqual(self.save('src/Main.py','x=2',1)['revision'],2)

    def test_paths_and_secret_guard(self):
        paths=['../x.py','C:/x.py','/x.py','src\\x.py','src//x.py','src/./x.py','src/.env','src/NUL.py','COM1.txt','src/CON.a.md','x.exe','x.lnk','src /x.py','x.py.','src/x.py:stream','a/b/c/d/e/f.md']
        for path in paths:
            with self.subTest(path=path),self.assertRaises(ValueError):self.save(path,'x')
        for body in ['sk-'+'x'*40,'한'*6000,'\x00','\ud800']:
            with self.assertRaises(ValueError):self.save('safe.txt',body)
        self.assertEqual(self.save('src/main.py','print("hello")')['revision'],1)

    def test_project_isolation(self):
        other=self.db.create('second',mode='engineering')
        self.save('readme.md','private')
        self.save('readme.md','different',job=other)
        with self.db.connect() as c:
            self.assertEqual(w.read(c,other,'readme.md')['body'],'different')
            self.assertEqual(w.read(c,self.job,'readme.md')['body'],'private')
            with self.assertRaises(KeyError):w.read(c,'a'*32,'readme.md')

    def test_export_new_snapshots_and_utf8(self):
        self.save('docs/Readme.md','안녕하세요\n')
        self.save('src/main.py','print(1)')
        with self.db.connect() as c:
            result=w.export(c,self.root,self.job,{'docs/Readme.md':1,'src/main.py':1})
            first=Path(result['directory'])
            self.assertEqual((first/'docs/Readme.md').read_bytes(),'안녕하세요\n'.encode())
            self.assertEqual((first/'src/main.py').read_text(),'print(1)')
        self.save('src/main.py','print(2)',1)
        with self.db.connect() as c:
            with self.assertRaises(ValueError):w.export(c,self.root,self.job,{'docs/Readme.md':1,'src/main.py':1})
            second=Path(w.export(c,self.root,self.job,{'docs/Readme.md':1,'src/main.py':2})['directory'])
            self.assertNotEqual(first,second)
            self.assertEqual((first/'src/main.py').read_text(),'print(1)')
            self.assertEqual((second/'src/main.py').read_text(),'print(2)')

    def test_export_symlink_denied(self):
        self.save('a.md','test')
        target=self.root/'other'; target.mkdir()
        try:(self.root/'workspace').symlink_to(target,target_is_directory=True)
        except OSError:self.skipTest('Symlink creation not permitted')
        with self.db.connect() as c:
            with self.assertRaises(ValueError):w.export(c,self.root,self.job,{'a.md':1})
        self.assertEqual(list(target.iterdir()),[])

    def test_approval_token_and_busy_guard(self):
        with Server(('127.0.0.1',0),self.engine) as server,patch('core.api_server.legacy_active',return_value=False),patch('core.api_server.ROOT',self.root):
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
            route='/api/jobs/'+self.job+'/workspace'
            def req(path,body=None,token=True):
                headers={'X-COREADX-Token':server.token} if token else {}
                if body is not None: headers['Content-Type']='application/json'
                with urlopen(Request(server.origin+path,data=json.dumps(body).encode() if body is not None else None,headers=headers),timeout=3) as response:return json.load(response)
            data={'path':'docs/test.md','body':'local text','expected_revision':0}
            try:
                for body in (None,{**data,'approved':True}):
                    with self.assertRaises(HTTPError) as exc:req(route,body,False)
                    self.assertEqual(exc.exception.code,403)
                with self.assertRaises(HTTPError) as exc:req(route,data)
                self.assertEqual(exc.exception.code,400)
                self.engine.active=object()
                with self.assertRaises(HTTPError) as exc:req(route,{**data,'approved':True})
                self.assertEqual(exc.exception.code,400)
                self.engine.active=None
                self.assertEqual(req(route,{**data,'approved':True})['revision'],1)
                self.assertEqual(req(route)[0]['path'],'docs/test.md')
                self.assertEqual(req(route+'?path=docs%2Ftest.md')['body'],'local text')
                with self.assertRaises(HTTPError):req(route+'/export',{'revisions':{'docs/test.md':1}})
                result=req(route+'/export',{'approved':True,'revisions':{'docs/test.md':1}})
                self.assertEqual(Path(result['directory'],'docs/test.md').read_text(),'local text')
                self.assertEqual(req('/api/health',token=False)['workspace_version'],'1.2.0')
                self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)
            finally:self.engine.active=None;server.shutdown();thread.join(3);self.engine.close()

    def test_bounds(self):
        with patch.object(w,'MAX_FILES',1),patch.object(w,'MAX_REVISIONS',2):
            self.save('a.md','one')
            with self.assertRaises(ValueError):self.save('b.md','two')
            self.save('a.md','two',1)
            with self.assertRaises(ValueError):self.save('a.md','three',2)

if __name__=='__main__':unittest.main()
