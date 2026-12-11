"""Explicitly approved unittest snapshots in local, restricted Linux containers.
No host execution fallback, package installation, external model call or Docker pull.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from core import workspace_v12 as workspace, security_v09 as security

VERSION = '1.4.0'
IMAGE = 'python:3.14-slim'
PROFILE = 'python-unittest'
TIMEOUT = 120
MAX_CAPTURE = 32768
MAX_PAYLOAD = 4_000_000
IMAGE_ID = re.compile(r'sha256:[a-f0-9]{64}\Z')
CONTAINER_ID = re.compile(r'[a-f0-9]{64}\Z')
RUN_ID = re.compile(r'[a-f0-9]{32}\Z')
LABEL = 'io.coreadx.test.run'
LIMITS = {'timeout_seconds': TIMEOUT, 'memory_mb': 256, 'cpus': 1, 'pids': 64, 'tmpfs_mb': 32, 'network': 'none'}
BOOTSTRAP = r'''
import json, pathlib, re, sys, unittest
root = pathlib.Path('/tmp/coreadx-project')
root.mkdir(mode=0o700)
raw = sys.stdin.buffer.readline(4000001)
if len(raw)>4000000 or not raw.endswith(b'\n'):
    raise SystemExit('Invalid snapshot input')
files = json.loads(raw)
if not isinstance(files, list) or not 1 <= len(files) <= 40:
    raise SystemExit('Invalid snapshot count')
for item in files:
    parts = item['path'].split('/')
    if not 1 <= len(parts) <= 5 or any(not re.fullmatch(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}', p) or p.endswith('.') for p in parts):
        raise SystemExit('Invalid snapshot path')
    path = root.joinpath(*parts)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('xb') as f:
        f.write(item['body'].encode('utf-8'))
# Only inside the container. Imports may execute project code.
import os
os.chdir(root)
sys.path.insert(0, str(root))
loader = unittest.TestLoader()
suite = loader.discover(str(root / 'tests'), pattern='test*.py', top_level_dir=str(root / 'tests'))
if suite.countTestCases() == 0:
    print('No unittest tests discovered.', flush=True)
    raise SystemExit(3)
result = unittest.TextTestRunner(verbosity=2).run(suite)
raise SystemExit(0 if result.wasSuccessful() else 1)
'''


def stamp():
    return datetime.now(timezone.utc).isoformat()


def init(conn):
    conn.executescript('''
      CREATE TABLE IF NOT EXISTS test_runs_v14 (
        id TEXT PRIMARY KEY, job_id TEXT NOT NULL REFERENCES jobs(id),
        snapshot_id TEXT NOT NULL, manifest TEXT NOT NULL, image_id TEXT NOT NULL,
        profile TEXT NOT NULL, status TEXT NOT NULL, started_at TEXT NOT NULL,
        finished_at TEXT, elapsed_ms INTEGER, exit_code INTEGER,
        output TEXT NOT NULL DEFAULT '', cleanup_pending INTEGER NOT NULL DEFAULT 1
      );
      CREATE INDEX IF NOT EXISTS test_runs_v14_job ON test_runs_v14(job_id,started_at);
    ''')


def recover(conn):
    # A crash must not silently authorize rerun or claim container removal.
    conn.execute("UPDATE test_runs_v14 SET status='interrupted',finished_at=?,cleanup_pending=1 WHERE status='running'",(stamp(),))


def unresolved(conn):
    return bool(conn.execute('SELECT 1 FROM test_runs_v14 WHERE cleanup_pending=1 LIMIT 1').fetchone())


def snapshot(conn, job_id):
    files=[]
    for f in workspace.list_files(conn,job_id):
        path=workspace.check_path(f['path'])
        detail=workspace.read(conn,job_id,path,f['revision'])
        body=detail['body']
        raw=workspace.check_body(body)
        digest=hashlib.sha256(raw).hexdigest()
        if digest!=f['sha256'] or len(raw)!=f['bytes']:
            raise ValueError('Workspace file integrity check failed')
        files.append({'path':path,'revision':f['revision'],'sha256':digest,'bytes':len(raw),'body':body})
    if not files or not any(re.fullmatch(r'tests/(?:[A-Za-z0-9_.-]+/)*test[^/]*\.py', f['path']) for f in files):
        raise ValueError('Save at least one tests/test*.py file in Workspace first')
    manifest=[{k:v for k,v in f.items() if k!='body'} for f in files]
    sid=hashlib.sha256(json.dumps(manifest,sort_keys=True,separators=(',',':')).encode()).hexdigest()
    return sid,manifest,files


def payload(files):
    raw=json.dumps([{'path':f['path'],'body':f['body']} for f in files],ensure_ascii=False,separators=(',',':')).encode('utf-8')+b'\n'
    if len(raw)>MAX_PAYLOAD:
        raise ValueError('Test snapshot too large')
    return raw


def safe_output(raw, truncated=False):
    text=raw.decode('utf-8',errors='replace')
    # Never interpret terminal escapes or HTML. Screen high-confidence secrets.
    text=re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]','',text)
    text=''.join(c for c in text if c in '\n\r\t' or ord(c)>=32 and ord(c)!=127)
    try: security.scan(text)
    except security.PolicyError: return '[Output withheld: possible credential]'
    return text[:16000]+('\n[Output truncated]' if truncated or len(text)>16000 else '')


def bounded_process(command, env, timeout, data=None):
    """Drain output without unbounded accumulation, even for untrusted test output."""
    kwargs={'stdin':subprocess.PIPE if data is not None else subprocess.DEVNULL,
            'stdout':subprocess.PIPE,'stderr':subprocess.STDOUT,'env':env,'shell':False}
    if os.name=='nt': kwargs['creationflags']=subprocess.CREATE_NO_WINDOW
    process=subprocess.Popen(command,**kwargs)
    output=bytearray(); clipped=[False]; errors=[]
    def read():
        try:
            while True:
                chunk=process.stdout.read(8192)
                if not chunk: break
                remaining=max(0,MAX_CAPTURE-len(output))
                output.extend(chunk[:remaining])
                if len(chunk)>remaining: clipped[0]=True
        except OSError: errors.append('read')
    def write():
        try:
            process.stdin.write(data); process.stdin.flush()
        except (OSError,ValueError): errors.append('write')
        finally:
            try: process.stdin.close()
            except OSError: pass
    reader=threading.Thread(target=read,daemon=True);reader.start()
    writer=None
    if data is not None:
        writer=threading.Thread(target=write,daemon=True);writer.start()
    timed_out=False
    try: process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out=True
        process.kill()
        try: process.wait(timeout=5)
        except subprocess.TimeoutExpired: pass
    finally:
        reader.join(3)
        if writer: writer.join(3)
        if not reader.is_alive(): process.stdout.close()
    incomplete=reader.is_alive() or bool(writer and writer.is_alive()) or bool(errors)
    return {'code':process.poll(),'raw':bytes(output),'truncated':clipped[0], 'timeout':timed_out, 'incomplete':incomplete}


class Docker:
    """Use only the local daemon with a fresh CLI config, no host mounts or tokens."""
    def __init__(self):
        self.cli=shutil.which('docker.exe' if os.name=='nt' else 'docker')
        if not self.cli: raise ValueError('Docker CLI not found. Install/start Docker Desktop in Linux-container mode first.')
        self.host='npipe:////./pipe/docker_engine' if os.name=='nt' else 'unix:///var/run/docker.sock'
        self.temp=tempfile.TemporaryDirectory(prefix='coreadx-docker-')
        # Avoid proxy env injection, remote contexts and user credential config.
        keep={'PATH','SYSTEMROOT','WINDIR','TEMP','TMP','TMPDIR','COMSPEC','PATHEXT','OS','HOME','USERPROFILE','LOCALAPPDATA','APPDATA','HOMEDRIVE','HOMEPATH'}
        self.env={k:v for k,v in os.environ.items() if k.upper() in keep}
    def close(self): self.temp.cleanup()
    def invoke(self,args,timeout=15,data=None):
        return bounded_process([self.cli,'--config',self.temp.name,'--host',self.host,*args],self.env,timeout,data)
    def checked(self,args,timeout=15):
        r=self.invoke(args,timeout)
        if r['code']!=0 or r['timeout'] or r['truncated'] or r['incomplete']:
            raise ValueError('Docker command failed or was incomplete. Check local Docker Desktop and the approved image.')
        return r['raw'].decode('utf-8',errors='strict').strip()
    def image(self):
        # No pull; check image by tag, then bind immutable local content ID.
        rows=json.loads(self.checked(['image','inspect',IMAGE]))
        if not isinstance(rows,list) or len(rows)!=1: raise ValueError('Unexpected image metadata')
        row=rows[0]; iid=row.get('Id','')
        if row.get('Os')!='linux' or not IMAGE_ID.fullmatch(iid) or (row.get('Config') or {}).get('Volumes'):
            raise ValueError('Only a local Linux image without declared volumes is accepted')
        return iid
    def create(self,run_id,image_id):
        if not RUN_ID.fullmatch(run_id) or not IMAGE_ID.fullmatch(image_id): raise ValueError('Invalid test execution identifier')
        args=['container','create','--pull=never','--name','coreadx-test-'+run_id,'--label',LABEL+'='+run_id,
              '--interactive','--network=none','--read-only','--user=65534:65534','--cap-drop=ALL',
              '--security-opt=no-new-privileges=true','--ipc=none','--cgroupns=private',
              '--memory=256m','--memory-swap=256m','--cpus=1','--pids-limit=64','--ulimit=nofile=128:128',
              '--tmpfs','/tmp:rw,nosuid,nodev,noexec,size=32m,mode=1777','--log-driver=none','--no-healthcheck',
              '--env','HOME=/tmp','--env','PYTHONPATH=','--entrypoint','python',image_id,'-I','-B','-u','-c',BOOTSTRAP]
        cid=self.checked(args,30)
        if not CONTAINER_ID.fullmatch(cid): raise ValueError('Unexpected container ID')
        # Inspect BEFORE execution. Refuse mounts, elevated privileges or unexpected image.
        row=self.inspect(cid)
        cfg=row['HostConfig'];labels=row['Config'].get('Labels') or {}
        if (row.get('Image')!=image_id or labels.get(LABEL)!=run_id or row.get('Name')!='/coreadx-test-'+run_id or
            cfg.get('Privileged') or cfg.get('NetworkMode')!='none' or not cfg.get('ReadonlyRootfs') or
            row['Config'].get('User')!='65534:65534' or cfg.get('Binds') or cfg.get('Mounts') or
            cfg.get('Devices') or cfg.get('DeviceRequests') or cfg.get('VolumesFrom') or cfg.get('PortBindings') or
            cfg.get('PidMode') not in ('',None,'private') or cfg.get('IpcMode')!='none' or
            cfg.get('Memory')!=268435456 or cfg.get('MemorySwap')!=268435456 or cfg.get('NanoCpus')!=1000000000 or
            cfg.get('PidsLimit')!=64 or 'ALL' not in [str(v).upper() for v in (cfg.get('CapDrop') or [])] or cfg.get('CapAdd') or
            not any(v in ('no-new-privileges','no-new-privileges=true','no-new-privileges: true') for v in (cfg.get('SecurityOpt') or [])) or
            any(v in ('seccomp=unconfined','apparmor=unconfined','label=disable') for v in (cfg.get('SecurityOpt') or [])) or
            set((cfg.get('Tmpfs') or {}).keys())!={'/tmp'} or
            row['Config'].get('Entrypoint')!=['python'] or row['Config'].get('Cmd')!=['-I','-B','-u','-c',BOOTSTRAP] or
            any(m.get('Type')!='tmpfs' or m.get('Destination')!='/tmp' for m in (row.get('Mounts') or []))):
            raise ValueError('Container isolation check failed; code was not started')
        return cid
    def inspect(self,cid):
        if not CONTAINER_ID.fullmatch(cid): raise ValueError('Invalid container ID')
        rows=json.loads(self.checked(['container','inspect',cid]))
        if not isinstance(rows,list) or len(rows)!=1: raise ValueError('Unexpected container metadata')
        return rows[0]
    def start(self,cid,data):
        if not CONTAINER_ID.fullmatch(cid): raise ValueError('Invalid container ID')
        return self.invoke(['container','start','--attach','--interactive',cid],TIMEOUT,data)
    def cleanup(self,run_id):
        """Remove only containers tagged by this exact recorded test run."""
        if not RUN_ID.fullmatch(run_id): return False
        def ids():
            raw=self.checked(['container','ls','--all','--quiet','--no-trunc','--filter','label='+LABEL+'='+run_id])
            values=raw.splitlines() if raw else []
            if any(not CONTAINER_ID.fullmatch(v) for v in values) or len(values)>1: raise ValueError('Unexpected cleanup targets')
            return values
        try:
            for cid in ids():
                row=self.inspect(cid)
                if row.get('Name')!='/coreadx-test-'+run_id or (row['Config'].get('Labels') or {}).get(LABEL)!=run_id: return False
                self.checked(['container','rm','--force',cid],15)
            return not ids()
        except Exception: return False


def preview(conn,job_id,docker):
    if unresolved(conn): raise ValueError('A previous test requires container cleanup first')
    if security.load()['paused']: raise ValueError('Execution is paused by the local security policy')
    sid,manifest,files=snapshot(conn,job_id)
    return {'snapshot_id':sid,'image':IMAGE,'image_id':docker.image(),'profile':PROFILE,'limits':LIMITS,'files':files}


def create_run(conn,job_id,data,docker):
    if data.get('approved') is not True or data.get('ack_code_execution') is not True:
        raise ValueError('Explicit approval of code execution required')
    if unresolved(conn): raise ValueError('Previous test requires cleanup before another execution')
    if security.load()['paused']: raise ValueError('Execution is paused by local security policy')
    sid,manifest,files=snapshot(conn,job_id)
    image_id=docker.image()
    if data.get('snapshot_id')!=sid or data.get('image_id')!=image_id or data.get('profile')!=PROFILE:
        raise ValueError('Snapshot or image changed; review again before approving')
    if conn.execute('SELECT COUNT(*) FROM test_runs_v14 WHERE job_id=?',(job_id,)).fetchone()[0]>=100:
        raise ValueError('Project test run limit reached (100)')
    raw=payload(files)
    rid=uuid.uuid4().hex
    conn.execute('INSERT INTO test_runs_v14(id,job_id,snapshot_id,manifest,image_id,profile,status,started_at) VALUES(?,?,?,?,?,?,?,?)',
                 (rid,job_id,sid,json.dumps(manifest),image_id,PROFILE,'running',stamp()))
    return rid,image_id,raw


def finish(conn,rid,status,elapsed,exit_code,output,clean):
    conn.execute('UPDATE test_runs_v14 SET status=?,finished_at=?,elapsed_ms=?,exit_code=?,output=?,cleanup_pending=? WHERE id=? AND status=\'running\'',
                 (status,stamp(),elapsed,exit_code,output,int(not clean),rid))


def execute(docker,rid,image_id,data):
    started=time.monotonic(); status='error';code=None;output=''; clean=False
    try:
        # Recheck pause immediately before creating the container.
        if security.load()['paused']: raise ValueError('Execution paused; no test started')
        cid=docker.create(rid,image_id)
        r=docker.start(cid,data)
        output=safe_output(r['raw'],r['truncated'])
        if r['timeout']:
            status='timeout';output+='\n[Execution time limit reached]'
        else:
            state=docker.inspect(cid)['State']
            if state.get('Running') or state.get('Status')!='exited':
                status='error';output+='\n[Container exit not confirmed]'
            elif r['incomplete']:
                status='error';output+='\n[Incomplete process I/O]'
            else:
                code=state.get('ExitCode')
                if type(code) is not int: raise ValueError('Invalid exit status')
                if state.get('OOMKilled'): status='resource_limit'
                elif code==0 and r['code']==0: status='passed'
                elif code==0: status='error';output+='\n[Docker attach exit status was not successful]'
                elif code==3: status='no_tests'
                elif code==1: status='failed'
                else: status='error'
    except Exception as exc:
        # Do not persist arbitrary daemon stderr or source input in errors.
        output+='\n'+safe_output(str(exc).encode('utf-8',errors='replace'))[:500]
    finally:
        try: clean=docker.cleanup(rid)
        except Exception: clean=False
    if not clean: output+='\n[Container cleanup not confirmed; new test runs blocked]'
    return status,round((time.monotonic()-started)*1000),code,output[:18000],clean


def history(conn,job_id):
    workspace.require_job(conn,job_id)
    rows=[]
    for row in conn.execute('SELECT id,job_id,snapshot_id,manifest,image_id,profile,status,started_at,finished_at,elapsed_ms,exit_code,cleanup_pending FROM test_runs_v14 WHERE job_id=? ORDER BY started_at DESC LIMIT 30',(job_id,)):
        item=dict(row);item['manifest']=json.loads(item['manifest']);item['cleanup_pending']=bool(item['cleanup_pending']);rows.append(item)
    pending=[dict(r) for r in conn.execute('SELECT id,job_id,status FROM test_runs_v14 WHERE cleanup_pending=1 ORDER BY started_at')]
    return {'runs':rows,'pending':pending}


def detail(conn,job_id,rid):
    workspace.require_job(conn,job_id)
    if not isinstance(rid,str) or not RUN_ID.fullmatch(rid): raise ValueError('Invalid run ID')
    row=conn.execute('SELECT * FROM test_runs_v14 WHERE job_id=? AND id=?',(job_id,rid)).fetchone()
    if row is None: raise KeyError('Test run not found')
    item=dict(row);item['manifest']=json.loads(item['manifest']);item['cleanup_pending']=bool(item['cleanup_pending']);return item


def cleanup_run(conn,job_id,rid,docker):
    row=detail(conn,job_id,rid)
    if row['status']=='running': raise ValueError('Cannot clean an active test run')
    if not row['cleanup_pending']: return True
    if not docker.cleanup(rid): raise ValueError('Container cleanup still unconfirmed. Check Docker Desktop; no new test will start.')
    conn.execute('UPDATE test_runs_v14 SET cleanup_pending=0 WHERE id=? AND job_id=?',(rid,job_id))
    return True
