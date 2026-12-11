"""Local Git integration uses real Git; GitHub operations use a fake REST service."""
import json
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request,urlopen
from urllib.error import HTTPError
from core import git_review_v13 as g, workspace_v12 as w, monitor
from core.task_manager import TaskManager
from core.api_server import Engine, Server
from test_monitor_v07 import FakeRuntime


class FakeGitHub:
    def __init__(self):
        self.repo='owner/repo';self.account='owner';self.base='a'*40;self.tree='b'*40
        self.new_tree='c'*40;self.remote='d'*40;self.default='main';self.visibility='private'
        self.calls=[];self.refs={};self.prs=[];self.root_entries=[];self.nested_entries=[]
    def api(self,endpoint,body=None):
        self.calls.append((endpoint,body))
        if endpoint=='user':return {'login':self.account}
        prefix='repos/'+self.repo
        if endpoint==prefix:return {'full_name':self.repo,'default_branch':self.default,'visibility':self.visibility,'permissions':{'push':True}}
        suffix=endpoint.removeprefix(prefix)
        if suffix.startswith('/git/ref/heads/'):
            name=suffix.removeprefix('/git/ref/heads/')
            return {'object':{'sha':self.base if name==self.default else self.refs[name]}}
        if suffix=='/git/commits/'+self.base:return {'tree':{'sha':self.tree}}
        if suffix=='/git/trees/'+self.tree:return {'tree':self.root_entries,'truncated':False}
        if suffix=='/git/trees/'+'e'*40:return {'tree':self.nested_entries,'truncated':False}
        if suffix=='/git/trees' and body:return {'sha':self.new_tree}
        if suffix=='/git/commits' and body:return {'sha':self.remote}
        if suffix=='/git/refs' and body:
            branch=body['ref'].removeprefix('refs/heads/')
            if branch in self.refs:raise ValueError('exists')
            self.refs[branch]=body['sha'];return {'ref':body['ref'],'object':{'sha':body['sha']}}
        if suffix.startswith('/pulls?'):return self.prs[:]
        if suffix=='/pulls' and body:
            self.prs.append({'number':7,'head':{'sha':self.remote},'draft':True});return self.prs[-1]
        raise AssertionError(endpoint)

@unittest.skipUnless(shutil.which('git'),'Git CLI is required for integration tests')
class GitTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);self.root=Path(tmp.name)
        self.db=TaskManager(self.root/'test.sqlite3');self.job=self.db.create('test git',mode='engineering')
        self.gh=FakeGitHub()
    def save(self,body='hello\n',path='src/main.py',rev=0,job=None):
        with self.db.connect() as c:return w.save(c,job or self.job,path,body,rev)
    def review(self,job=None):
        with self.db.connect() as c:return g.review(c,self.root,job or self.job)
    def commit(self,review=None):
        with self.db.connect() as c:
            return g.commit(c,self.root,self.job,{'review_id':(review or g.review(c,self.root,self.job))['review_id'],'message':'Reviewed change','note':'Human review; tests not run'})
    def prepare(self):
        self.save();self.commit()
        with self.db.connect() as c:return g.remote_preview(c,self.root,self.job,'owner/repo',self.gh)
    def publish(self,preview):
        with self.db.connect() as c:return g.publish(c,self.root,self.job,{'repo':'owner/repo','approval_id':preview['approval_id'],'ack_external':True},self.gh)
    def pr(self,local_sha):
        with self.db.connect() as c:return g.draft_pr(c,self.root,self.job,{'repo':'owner/repo','local_sha':local_sha,'title':'Review snapshot','ack_external':True},self.gh)
    def test_real_git_revision_review_history(self):
        self.save('hello\n'); self.save('한글\r\n','docs/Readme.md'); self.save('','empty.txt')
        r=self.review();self.assertEqual(len(r['changes']),3);self.assertFalse((self.root/'workspace').exists())
        first=self.commit(r)['sha'];r=self.review();self.assertEqual(r['head'],first);self.assertEqual(r['changes'],[]);self.assertIn('Human review',r['history'][0]['message'])
        self.save('world\n',rev=1);r=self.review();self.assertIn('-hello\n+world',r['changes'][0]['diff']);second=self.commit(r)['sha'];self.assertNotEqual(first,second)
        git=g.LocalGit(self.root,self.job);self.assertEqual(git.files(second)['docs/Readme.md'],'한글\r\n'.encode());self.assertEqual(git.files(second)['empty.txt'],b'');self.assertEqual(len(self.review()['history']),2)
        self.assertEqual(git.execute(['rev-parse',second+'^']).stdout.decode().strip(),first)
        self.assertEqual(monitor.summary(self.db)['totals']['calls'],0)
    def test_stale_review_and_noop(self):
        self.save();old=self.review();self.save('new',rev=1)
        with self.assertRaisesRegex(ValueError,'changed'):self.commit(old)
        self.commit()
        with self.assertRaisesRegex(ValueError,'No workspace'):self.commit()
    def test_isolation_and_invalid_destinations(self):
        self.save();self.commit();other=self.db.create('other',mode='engineering');self.save('other',job=other)
        self.assertIsNone(self.review(other)['head'])
        for repo in ('https://github.com/owner/repo','../repo','owner/repo.git','owner/repo?x','owner/repo/extra'):
            with self.assertRaises(ValueError):g.repo_name(repo)
        for bad in ('../out.py','C:/out.py','src/.git/config'):
            with self.assertRaises(ValueError):self.save(path=bad)
    def test_remote_preview_and_publish_and_draft(self):
        preview=self.prepare();self.assertFalse(any(body is not None for _,body in self.gh.calls));self.assertEqual(preview['visibility'],'private')
        out=self.publish(preview);self.assertEqual(out['remote_sha'],self.gh.remote);writes=[(a,b) for a,b in self.gh.calls if b is not None];self.assertEqual(len(writes),3)
        self.assertEqual(writes[0][1]['tree'][0]['path'],'coreadx/'+self.job+'/src/main.py');self.assertEqual(writes[0][1]['tree'][0]['content'],'hello\n');self.assertEqual(writes[1][1]['parents'],[self.gh.base]);self.assertNotIn('force',writes[2][1]);self.assertEqual(writes[2][1]['ref'],'refs/heads/'+out['head_branch'])
        with self.assertRaises(ValueError):self.publish(preview)
        result=self.pr(out['local_sha']);self.assertEqual(result['url'],'https://github.com/owner/repo/pull/7');self.assertTrue(self.gh.calls[-1][1]['draft']);self.assertEqual(self.pr(out['local_sha'])['number'],7)
        self.assertEqual(len([x for x,b in self.gh.calls if x.endswith('/pulls') and b is not None]),1)
        self.assertEqual(self.review()['publications'][0]['pr_number'],7)
    def test_remote_stale_and_existing_path(self):
        p=self.prepare();self.gh.visibility='public'
        with self.assertRaisesRegex(ValueError,'changed'):self.publish(p)
        self.gh.visibility='private';self.gh.base='f'*40
        with self.assertRaisesRegex(ValueError,'changed'):self.publish(p)
        self.gh.root_entries=[{'path':'coreadx','type':'tree','sha':'e'*40}];self.gh.nested_entries=[{'path':self.job,'type':'tree'}]
        with self.db.connect() as c:
            with self.assertRaisesRegex(ValueError,'already exists'):g.remote_preview(c,self.root,self.job,'owner/repo',self.gh)
        self.assertFalse(any(body is not None for _,body in self.gh.calls))
    def test_branch_or_base_changed_blocks_pr(self):
        out=self.publish(self.prepare());self.gh.refs[out['head_branch']]='f'*40
        with self.assertRaisesRegex(ValueError,'Published branch changed'):self.pr(out['local_sha'])
        self.gh.refs[out['head_branch']]=self.gh.remote;self.gh.base='f'*40
        with self.assertRaisesRegex(ValueError,'Default branch advanced'):self.pr(out['local_sha'])
    def test_review_requires_committed_current_files(self):
        self.save()
        with self.db.connect() as c:
            with self.assertRaisesRegex(ValueError,'commit all'):g.remote_preview(c,self.root,self.job,'owner/repo',self.gh)
        self.commit();self.save('new',rev=1)
        with self.db.connect() as c:
            with self.assertRaisesRegex(ValueError,'commit all'):g.remote_preview(c,self.root,self.job,'owner/repo',self.gh)
        self.assertFalse(self.gh.calls)
    def test_http_token_approval_and_busy(self):
        self.save();engine=Engine(self.db,FakeRuntime)
        with Server(('127.0.0.1',0),engine) as server,patch('core.api_server.legacy_active',return_value=False),patch('core.api_server.ROOT',self.root):
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();route='/api/jobs/'+self.job+'/git'
            def req(path,body=None,token=True):
                headers={'X-COREADX-Token':server.token} if token else {}
                if body is not None:headers['Content-Type']='application/json'
                with urlopen(Request(server.origin+path,data=json.dumps(body).encode() if body is not None else None,headers=headers),timeout=10) as res:return json.load(res)
            try:
                with self.assertRaises(HTTPError) as exc:req(route,token=False)
                self.assertEqual(exc.exception.code,403)
                r=req(route);data={'review_id':r['review_id'],'message':'Review','note':'Manual check'}
                with self.assertRaises(HTTPError) as exc:req(route+'/commit',data)
                self.assertEqual(exc.exception.code,400)
                engine.active=object()
                with self.assertRaises(HTTPError) as exc:req(route+'/commit',{**data,'approved':True})
                self.assertEqual(exc.exception.code,400);engine.active=None
                self.assertEqual(req(route+'/commit',{**data,'approved':True})['sha'],req(route)['head'])
                self.assertEqual(req('/api/health',token=False)['git_version'],'1.3.0')
            finally:engine.active=None;server.shutdown();thread.join(3);engine.close()

if __name__=='__main__':unittest.main()
