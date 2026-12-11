"""Approved local Git snapshots and optional GitHub draft PRs.
No checkout, shell, model calls, merge, force push, or arbitrary remote URL.
"""
import difflib
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import quote, urlencode
from core import workspace_v12 as ws, security_v09 as security

VERSION = '1.3.0'
SHA = re.compile(r'[a-f0-9]{40}\Z')
OWNER = re.compile(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?\Z')
REPO = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,99}\Z')


def init(conn):
    conn.executescript('''CREATE TABLE IF NOT EXISTS git_publications (
        job_id TEXT NOT NULL REFERENCES jobs(id), repo TEXT NOT NULL,
        local_sha TEXT NOT NULL, base_branch TEXT NOT NULL, base_sha TEXT NOT NULL,
        head_branch TEXT NOT NULL, remote_sha TEXT NOT NULL, visibility TEXT NOT NULL,
        account TEXT NOT NULL, pr_number INTEGER, created_at TEXT NOT NULL,
        PRIMARY KEY(job_id,repo,local_sha), UNIQUE(repo,head_branch));''')


def hash_json(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()


def oid(value):
    if not isinstance(value,str) or not SHA.fullmatch(value):
        raise ValueError('Invalid Git object ID')
    return value


def text(value, label, maximum):
    if not isinstance(value,str) or not 1<=len(value.strip())<=maximum or any(ord(c)<32 and c not in '\n\r\t' for c in value):
        raise ValueError('Invalid '+label)
    value=value.strip()
    security.scan(value)
    return value


def repo_name(value):
    if not isinstance(value,str) or value.count('/')!=1:
        raise ValueError('Enter GitHub owner/repository, not a URL')
    owner,name=value.split('/')
    if not OWNER.fullmatch(owner) or not REPO.fullmatch(name) or name.endswith('.') or name.lower().endswith('.git'):
        raise ValueError('Invalid GitHub owner/repository')
    return value.lower()


def git_env(extra=None):
    # Never inherit a caller's Git directory/index/config overrides.
    env={k:v for k,v in os.environ.items() if not k.upper().startswith('GIT_')}
    env.update(GIT_CONFIG_NOSYSTEM='1',GIT_CONFIG_GLOBAL=os.devnull,GIT_TERMINAL_PROMPT='0',GIT_AUTHOR_NAME='COREADX Local Review',GIT_AUTHOR_EMAIL='review@coreadx.invalid',GIT_COMMITTER_NAME='COREADX Local Review',GIT_COMMITTER_EMAIL='review@coreadx.invalid')
    if extra: env.update(extra)
    return env


def cli(name):
    path=shutil.which(name)
    if not path: raise ValueError(name+' CLI not found. Install it and restart Studio.')
    return str(Path(path).resolve())


def run(args, cwd, data=None, env=None, timeout=30):
    try:
        flags=getattr(subprocess,'CREATE_NO_WINDOW',0) if os.name=='nt' else 0
        return subprocess.run(args,cwd=cwd,input=data if data is not None else b'',stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=timeout,env=env,shell=False,creationflags=flags)
    except (OSError,subprocess.TimeoutExpired) as exc:
        raise ValueError('CLI unavailable or timed out. Check installation and operation state before retrying.') from exc


def workspace_snapshot(conn,job_id):
    entries=[]; bodies={}
    for f in ws.list_files(conn,job_id):
        path=ws.check_path(f['path'])
        detail=ws.read(conn,job_id,path,f['revision'])
        data=ws.check_body(detail['body'])
        if hashlib.sha256(data).hexdigest()!=f['sha256']:
            raise ValueError('Workspace integrity mismatch')
        entries.append({'path':path,'revision':f['revision'],'sha256':f['sha256'],'bytes':len(data)})
        bodies[path]=data
    return entries,bodies


class LocalGit:
    def __init__(self,root,job_id):
        if not re.fullmatch(r'[a-f0-9]{32}',job_id): raise ValueError('Invalid project ID')
        self.root=Path(root).resolve()
        self.base=self.root/'workspace'/job_id
        self.repo=self.base/'git-v13.git'
        self.hooks=self.base/'git-v13-empty-hooks'
        self.git=cli('git')
        # Do not create directories on read-only previews.
        for p in (self.root/'workspace',self.base,self.repo,self.hooks):
            if p.exists() or p.is_symlink(): ws.safe_dir(p)
        if self.hooks.exists() and any(self.hooks.iterdir()): raise ValueError('Local Git hooks directory is not empty')
        if self.repo.exists() and not (self.repo/'HEAD').is_file(): raise ValueError('Unrecognized local Git store; inspect it before retrying')

    def execute(self,args,data=None,extra=None,check=True):
        result=run([self.git,'--git-dir='+str(self.repo),'-c','core.hooksPath='+str(self.hooks),'-c','commit.gpgsign=false','-c','core.fsmonitor=false',*args],self.root,data,git_env(extra))
        if check and result.returncode: raise ValueError('Local Git command failed: '+args[0]+' (exit '+str(result.returncode)+')')
        return result

    def initialize(self):
        if self.repo.exists(): return
        ws.safe_dir(self.root/'workspace');ws.safe_dir(self.base);ws.safe_dir(self.hooks)
        self.repo.mkdir()
        result=run([self.git,'init','--bare','--initial-branch=main','--object-format=sha1','--template=',str(self.repo)],self.root,env=git_env())
        if result.returncode: raise ValueError('Git initialization failed. Inspect the new local repository before retrying.')

    def head(self):
        if not self.repo.exists(): return None
        check=self.execute(['show-ref','--verify','--quiet','refs/heads/main'],check=False)
        if check.returncode==1: return None
        if check.returncode: raise ValueError('Cannot inspect local Git branch')
        return oid(self.execute(['rev-parse','--verify','refs/heads/main']).stdout.decode().strip())

    def files(self,head):
        if head is None: return {}
        data=self.execute(['ls-tree','-r','-z',oid(head)]).stdout
        files={}
        for record in data.split(b'\0'):
            if not record: continue
            meta,path=record.split(b'\t',1)
            mode,kind,blob=meta.decode('ascii').split()
            path=ws.check_path(path.decode('utf-8'))
            if mode!='100644' or kind!='blob': raise ValueError('Unexpected non-text local Git entry')
            body=self.execute(['cat-file','blob',oid(blob)]).stdout
            if len(body)>ws.MAX_BYTES or ws.check_body(body.decode('utf-8'))!=body: raise ValueError('Invalid committed text')
            files[path]=body
            if len(files)>ws.MAX_FILES: raise ValueError('Local Git file limit exceeded')
        return files

    def history(self):
        head=self.head()
        if not head:return []
        raw=self.execute(['log','-n','20','--format=%H%x1f%aI%x1f%B%x1e',head]).stdout.decode('utf-8','replace')
        history=[]
        for record in raw.split('\x1e'):
            if not record.strip():continue
            sha,date,msg=record.strip('\n').split('\x1f',2)
            history.append({'sha':oid(sha),'date':date,'message':msg.strip()})
        return history

    def commit(self,head,bodies,message,note):
        self.initialize()
        # Write a fresh temporary index from only the approved SQLite bytes.
        with tempfile.TemporaryDirectory(prefix='coreadx-index-',dir=self.base) as tmp:
            extra={'GIT_INDEX_FILE':str(Path(tmp)/'index')}
            self.execute(['read-tree','--empty'],extra=extra)
            lines=[]
            for path,body in sorted(bodies.items()):
                blob=oid(self.execute(['hash-object','-w','--stdin','--no-filters'],body).stdout.decode().strip())
                lines.append(f'100644 {blob}\t{path}\n')
            self.execute(['update-index','--index-info'],''.join(lines).encode(),extra)
            tree=oid(self.execute(['write-tree'],extra=extra).stdout.decode().strip())
            args=['commit-tree',tree]+(['-p',oid(head)] if head else [])
            new=oid(self.execute(args,(message+'\n\nFounder review:\n'+note+'\n').encode()).stdout.decode().strip())
            self.execute(['update-ref','refs/heads/main',new,head or '0'*40])
        return new


def review(conn,root,job_id):
    entries,bodies=workspace_snapshot(conn,job_id)
    git=LocalGit(root,job_id);head=git.head();old=git.files(head)
    changes=[]
    for path in sorted(set(old)|set(bodies)):
        before=old.get(path);after=bodies.get(path)
        if before==after:continue
        a=(before or b'').decode('utf-8'); b=(after or b'').decode('utf-8')
        # Keep newlines in the diff; final-newline changes are also shown by byte/hash metadata.
        lines=difflib.unified_diff(a.splitlines(keepends=True),b.splitlines(keepends=True),fromfile='a/'+path,tofile='b/'+path)
        diff=''.join(line if line.endswith('\n') else line+'\n\\ No newline at end of line\n' for line in lines)
        changes.append({'path':path,'kind':'added' if before is None else 'deleted' if after is None else 'modified','diff':diff,'old_sha256':hashlib.sha256(before).hexdigest() if before is not None else None,'new_sha256':hashlib.sha256(after).hexdigest() if after is not None else None})
    return {'head':head,'files':entries,'changes':changes,'review_id':hash_json({'head':head,'files':entries}),'history':git.history(),'snapshot': [{'path':p,'body':b.decode('utf-8')} for p,b in sorted(bodies.items())],'publications':publications(conn,job_id),'github_cli':bool(shutil.which('gh'))}


def commit(conn,root,job_id,data):
    current=review(conn,root,job_id)
    if data.get('review_id')!=current['review_id']: raise ValueError('Workspace or Git HEAD changed; review again')
    if not current['changes'] or not current['files']: raise ValueError('No workspace changes to commit')
    message=text(data.get('message'),'commit message',120)
    if '\n' in message or '\r' in message: raise ValueError('Commit title must be one line')
    note=text(data.get('note'),'review note',2000)
    entries,bodies=workspace_snapshot(conn,job_id)
    return {'sha':LocalGit(root,job_id).commit(current['head'],bodies,message,note),'file_count':len(entries)}


class GitHub:
    """Use the user's already authenticated GitHub CLI. No credential storage."""
    def __init__(self,root):
        self.root=Path(root).resolve();self.gh=cli('gh')

    def api(self,endpoint,body=None):
        env={k:v for k,v in os.environ.items() if k.upper() not in {'GH_DEBUG','DEBUG','GH_FORCE_TTY','GH_REPO'}}
        env.update(GH_HOST='github.com',GH_PROMPT_DISABLED='1',GH_NO_UPDATE_NOTIFIER='1',GH_NO_EXTENSION_UPDATE_NOTIFIER='1',GH_PAGER='cat',NO_COLOR='1')
        args=[self.gh,'api','--hostname','github.com','--method','GET' if body is None else 'POST','-H','Accept: application/vnd.github+json',endpoint]
        if body is not None: args+=['--input','-']
        result=run(args,self.root,None if body is None else json.dumps(body,ensure_ascii=False).encode(),env,timeout=45)
        if result.returncode:
            # Exclude stderr and response bodies: they may contain credentials or repository content.
            found=re.search(rb'HTTP (\d{3})',result.stderr)
            code=found.group(1).decode() if found else 'unknown'
            raise ValueError('GitHub API request failed (HTTP '+code+'). Check gh auth, repository permissions and branch/PR state before retrying.')
        try:return json.loads(result.stdout)
        except (ValueError,UnicodeError):raise ValueError('Unexpected GitHub response. Verify remote state before retrying.') from None


def publications(conn,job_id):
    ws.require_job(conn,job_id)
    return [dict(row) for row in conn.execute('SELECT * FROM git_publications WHERE job_id=? ORDER BY created_at DESC',(job_id,))]


def committed(conn,root,job_id):
    entries,bodies=workspace_snapshot(conn,job_id)
    git=LocalGit(root,job_id);head=git.head()
    if not head or not entries or bodies!=git.files(head):
        raise ValueError('Review and commit all current workspace files before GitHub publication')
    return head,entries,bodies


def tree_entries(gh,repo,tree):
    obj=gh.api('repos/'+repo+'/git/trees/'+oid(tree))
    if obj.get('truncated') or not isinstance(obj.get('tree'),list):raise ValueError('GitHub tree too large or unavailable; no publication allowed')
    return obj['tree']


def remote_preview(conn,root,job_id,repo,gh=None):
    repo=repo_name(repo)
    head,entries,_=committed(conn,root,job_id)
    gh=gh or GitHub(root)
    account=gh.api('user').get('login')
    if not isinstance(account,str) or not account:raise ValueError('GitHub account could not be identified')
    meta=gh.api('repos/'+repo)
    if repo_name(meta.get('full_name'))!=repo or meta.get('archived') or meta.get('disabled'):
        raise ValueError('GitHub repository unavailable or read-only')
    visibility=meta.get('visibility') or ('private' if meta.get('private') else 'public')
    if visibility not in ('private','public','internal'): raise ValueError('Unknown repository visibility')
    if meta.get('permissions',{}).get('push') is not True:raise ValueError('GitHub account has no repository push permission')
    branch=meta.get('default_branch')
    if not isinstance(branch,str) or not 1<=len(branch)<=255:raise ValueError('Repository needs an existing default branch')
    ref=gh.api('repos/'+repo+'/git/ref/heads/'+quote(branch,safe='/'))
    base=oid(ref['object']['sha'])
    base_tree=oid(gh.api('repos/'+repo+'/git/commits/'+base)['tree']['sha'])
    # Only publish in a fresh, project-specific directory. Never overwrite remote paths.
    folders=[x for x in tree_entries(gh,repo,base_tree) if str(x.get('path','')).lower()=='coreadx']
    if folders:
        if len(folders)!=1 or folders[0].get('path')!='coreadx' or folders[0].get('type')!='tree':raise ValueError('Remote coreadx path conflicts')
        if any(str(x.get('path','')).lower()==job_id for x in tree_entries(gh,repo,folders[0]['sha'])):
            raise ValueError('Remote project directory already exists on the default branch. This version never overwrites it.')
    prefix='coreadx/'+job_id+'/'
    dest={'repo':repo,'account':account,'visibility':visibility,'local_sha':head,'base_branch':branch,'base_sha':base,'base_tree':base_tree,'head_branch':'coreadx/'+job_id+'-'+head[:12],'prefix':prefix,'files':entries}
    return {**dest,'approval_id':hash_json(dest)}


def publish(conn,root,job_id,data,gh=None):
    if data.get('ack_external') is not True:raise ValueError('Explicit external publication acknowledgement required')
    security.load()
    gh=gh or GitHub(root)
    dest=remote_preview(conn,root,job_id,data.get('repo'),gh)
    if data.get('approval_id')!=dest['approval_id']:raise ValueError('Destination, account, base branch or local commit changed; preview again')
    if conn.execute('SELECT 1 FROM git_publications WHERE job_id=? AND repo=? AND local_sha=?',(job_id,dest['repo'],dest['local_sha'])).fetchone():raise ValueError('This commit is already published; use its recorded branch')
    head,entries,bodies=committed(conn,root,job_id)
    if head!=dest['local_sha'] or entries!=dest['files']:raise ValueError('Local snapshot changed')
    base='repos/'+dest['repo']
    tree=oid(gh.api(base+'/git/trees',{'base_tree':dest['base_tree'],'tree':[{'path':dest['prefix']+path,'mode':'100644','type':'blob','content':body.decode('utf-8')} for path,body in sorted(bodies.items())]})['sha'])
    remote=oid(gh.api(base+'/git/commits',{'message':'COREADX reviewed workspace '+head[:12],'tree':tree,'parents':[dest['base_sha']]})['sha'])
    # POST creates only; never updates or forces an existing ref.
    try:
        created=gh.api(base+'/git/refs',{'ref':'refs/heads/'+dest['head_branch'],'sha':remote})
        if created.get('ref')!='refs/heads/'+dest['head_branch'] or created.get('object',{}).get('sha')!=remote:raise ValueError('Unexpected branch response')
    except (ValueError,KeyError,TypeError) as exc:
        raise ValueError('Branch creation was not confirmed. Inspect GitHub branch '+dest['head_branch']+' before retrying; existing branches are never overwritten.') from exc
    conn.execute('INSERT INTO git_publications VALUES(?,?,?,?,?,?,?,?,?,NULL,?)',(job_id,dest['repo'],head,dest['base_branch'],dest['base_sha'],dest['head_branch'],remote,dest['visibility'],dest['account'],ws.stamp()))
    return {'repo':dest['repo'],'local_sha':head,'head_branch':dest['head_branch'],'remote_sha':remote,'base_branch':dest['base_branch']}


def draft_pr(conn,root,job_id,data,gh=None):
    repo=repo_name(data.get('repo'));head=oid(data.get('local_sha'))
    row=conn.execute('SELECT * FROM git_publications WHERE job_id=? AND repo=? AND local_sha=?',(job_id,repo,head)).fetchone()
    if row is None:raise ValueError('No recorded published branch')
    if row['pr_number'] is not None:return {'repo':repo,'number':row['pr_number'],'url':f'https://github.com/{repo}/pull/{row["pr_number"]}','existing':True}
    title=text(data.get('title'),'pull request title',120)
    if '\n' in title or '\r' in title:raise ValueError('PR title must be one line')
    if data.get('ack_external') is not True:raise ValueError('Explicit PR publication acknowledgement required')
    security.load()
    gh=gh or GitHub(root);base='repos/'+repo
    if gh.api('user').get('login')!=row['account']:raise ValueError('GitHub account changed; use the original account')
    meta=gh.api(base)
    visibility=meta.get('visibility') or ('private' if meta.get('private') else 'public')
    if repo_name(meta.get('full_name'))!=repo or meta.get('default_branch')!=row['base_branch'] or visibility!=row['visibility'] or meta.get('archived') or meta.get('disabled'):raise ValueError('Remote repository, visibility or default branch changed; inspect GitHub before creating PR')
    branch_ref=gh.api(base+'/git/ref/heads/'+quote(row['head_branch'],safe='/'))
    if branch_ref['object']['sha']!=row['remote_sha']:raise ValueError('Published branch changed; inspect GitHub before creating PR')
    current_base=gh.api(base+'/git/ref/heads/'+quote(row['base_branch'],safe='/'))
    if current_base['object']['sha']!=row['base_sha']:raise ValueError('Default branch advanced; inspect diff and create PR manually on GitHub')
    query=urlencode({'state':'all','head':repo.split('/')[0]+':'+row['head_branch'],'base':row['base_branch']})
    existing=gh.api(base+'/pulls?'+query)
    if not isinstance(existing,list):raise ValueError('Unexpected existing PR lookup response')
    if existing:
        if len(existing)!=1 or existing[0].get('head',{}).get('sha')!=row['remote_sha']:raise ValueError('Existing PR needs manual review')
        result=existing[0]
    else:
        result=gh.api(base+'/pulls',{'title':title,'head':row['head_branch'],'base':row['base_branch'],'body':'Reviewed COREADX workspace snapshot. Local commit: '+head+'\n\nReview and test the generated files before merging. No executed tests or automatic merge are claimed.','draft':True})
    number=result.get('number')
    if type(number) is not int or number<1:raise ValueError('PR result not confirmed. Check GitHub before retrying.')
    conn.execute('UPDATE git_publications SET pr_number=? WHERE job_id=? AND repo=? AND local_sha=?',(number,job_id,repo,head))
    return {'repo':repo,'number':number,'url':f'https://github.com/{repo}/pull/{number}','existing':bool(existing)}
