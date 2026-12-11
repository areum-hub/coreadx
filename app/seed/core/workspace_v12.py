"""Local project files with immutable revisions and explicitly approved exports.
No tool execution, model calls, or automatic file attachment to prompts.
"""
import hashlib
import re
import stat
import uuid
from datetime import datetime, timezone
from pathlib import Path
from core import security_v09 as security

VERSION = '1.2.0'
MAX_BYTES = 16000
MAX_FILES = 40
MAX_REVISIONS = 200
EXTENSIONS = {'.md','.txt','.py','.js','.ts','.tsx','.jsx','.css','.html','.json','.yaml','.yml','.toml','.sql','.ps1','.java','.cs','.go','.rs','.xml','.csv','.ini','.c','.cpp','.h','.hpp','.sh'}
RESERVED = {'CON','PRN','AUX','NUL','CONIN$','CONOUT$'} | {f'{p}{i}' for p in ('COM','LPT') for i in range(10)}
SEGMENT = re.compile(r'[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}\Z')


def stamp():
    return datetime.now(timezone.utc).isoformat()


def init(conn):
    conn.executescript('''
      CREATE TABLE IF NOT EXISTS workspace_files (
        job_id TEXT NOT NULL REFERENCES jobs(id), path_key TEXT NOT NULL,
        path TEXT NOT NULL, current_revision INTEGER NOT NULL,
        PRIMARY KEY(job_id,path_key)
      );
      CREATE TABLE IF NOT EXISTS workspace_revisions (
        job_id TEXT NOT NULL, path_key TEXT NOT NULL, revision INTEGER NOT NULL,
        body TEXT NOT NULL, sha256 TEXT NOT NULL, bytes INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY(job_id,path_key,revision),
        FOREIGN KEY(job_id,path_key) REFERENCES workspace_files(job_id,path_key)
      );
    ''')


def check_path(path):
    if not isinstance(path,str) or not 1 <= len(path) <= 160:
        raise ValueError('Enter a relative file path (1-160 ASCII characters)')
    parts=path.split('/')
    if len(parts)>5 or any(not SEGMENT.fullmatch(p) or p.endswith('.') or p.split('.')[0].upper() in RESERVED for p in parts):
        raise ValueError('Invalid relative path; use letters, digits, underscores, hyphens and dots only')
    if Path(parts[-1]).suffix.lower() not in EXTENSIONS:
        raise ValueError('Unsupported text file extension')
    security.scan(path)
    return path


def check_body(body):
    if not isinstance(body,str) or any(ord(c)<32 and c not in '\n\r\t' for c in body):
        raise ValueError('Only plain text file content is supported')
    try:
        data=body.encode('utf-8')
    except UnicodeError:
        raise ValueError('Invalid Unicode text') from None
    if len(data)>MAX_BYTES:
        raise ValueError('File exceeds 16000 UTF-8 bytes')
    security.scan(body)
    return data


def require_job(conn,job_id):
    if not isinstance(job_id,str) or not re.fullmatch(r'[a-f0-9]{32}',job_id):
        raise ValueError('Invalid project ID')
    if conn.execute('SELECT 1 FROM jobs WHERE id=?',(job_id,)).fetchone() is None:
        raise KeyError('Job not found')


def list_files(conn,job_id):
    require_job(conn,job_id)
    return [dict(r) for r in conn.execute('''SELECT f.path,f.current_revision AS revision,r.sha256,r.bytes,r.created_at
      FROM workspace_files f JOIN workspace_revisions r ON r.job_id=f.job_id AND r.path_key=f.path_key AND r.revision=f.current_revision
      WHERE f.job_id=? ORDER BY f.path_key''',(job_id,))]


def read(conn,job_id,path,revision=None):
    require_job(conn,job_id)
    path=check_path(path)
    row=conn.execute('SELECT * FROM workspace_files WHERE job_id=? AND path_key=?',(job_id,path.lower())).fetchone()
    if row is None: raise KeyError('Workspace file not found')
    if revision is not None and (type(revision) is not int or not 1<=revision<=MAX_REVISIONS):
        raise ValueError('Invalid revision')
    rev=row['current_revision'] if revision is None else revision
    detail=conn.execute('SELECT revision,body,sha256,bytes,created_at FROM workspace_revisions WHERE job_id=? AND path_key=? AND revision=?',(job_id,row['path_key'],rev)).fetchone()
    if detail is None: raise KeyError('Revision not found')
    history=[dict(r) for r in conn.execute('SELECT revision,sha256,bytes,created_at FROM workspace_revisions WHERE job_id=? AND path_key=? ORDER BY revision DESC',(job_id,row['path_key']))]
    return {'path':row['path'],'current_revision':row['current_revision'],**dict(detail),'history':history}


def save(conn,job_id,path,body,expected_revision):
    require_job(conn,job_id)
    path=check_path(path)
    data=check_body(body)
    if type(expected_revision) is not int or expected_revision<0:
        raise ValueError('Expected revision required')
    key=path.lower()
    row=conn.execute('SELECT * FROM workspace_files WHERE job_id=? AND path_key=?',(job_id,key)).fetchone()
    current=row['current_revision'] if row else 0
    if current!=expected_revision:
        raise ValueError('File revision changed or path already exists; reload before saving')
    if row and row['path']!=path:
        raise ValueError('Use the existing path spelling')
    if row is None:
        existing=conn.execute('SELECT path,path_key FROM workspace_files WHERE job_id=?',(job_id,)).fetchall()
        if len(existing)>=MAX_FILES: raise ValueError('Project file limit reached')
        for other in existing:
            k=other['path_key']
            if key.startswith(k+'/') or k.startswith(key+'/'):
                raise ValueError('File and folder paths conflict')
            for a,b in zip(path.split('/')[:-1],other['path'].split('/')[:-1]):
                if a.lower()!=b.lower(): break
                if a!=b: raise ValueError('Use consistent directory capitalization')
    count=conn.execute('SELECT COUNT(*) FROM workspace_revisions WHERE job_id=?',(job_id,)).fetchone()[0]
    if count>=MAX_REVISIONS: raise ValueError('Project revision limit reached')
    rev=current+1
    conn.execute('''INSERT INTO workspace_files(job_id,path_key,path,current_revision) VALUES(?,?,?,?)
      ON CONFLICT(job_id,path_key) DO UPDATE SET current_revision=excluded.current_revision''',(job_id,key,path,rev))
    conn.execute('INSERT INTO workspace_revisions VALUES(?,?,?,?,?,?,?)',(job_id,key,rev,body,hashlib.sha256(data).hexdigest(),len(data),stamp()))
    return read(conn,job_id,path)


def safe_dir(path):
    # Existing Windows junctions/reparse points and symlinks are not accepted.
    try: path.mkdir()
    except FileExistsError: pass
    s=path.lstat()
    if not stat.S_ISDIR(s.st_mode) or getattr(s,'st_file_attributes',0)&0x400:
        raise ValueError('Workspace export path is not a normal directory')
    return path


def export(conn,root,job_id,expected):
    """Write a fresh on-disk snapshot; do not overwrite or read arbitrary local files."""
    files=list_files(conn,job_id)
    if not files: raise ValueError('No workspace files to export')
    actual={f['path']:f['revision'] for f in files}
    if not isinstance(expected,dict) or any(type(v) is not int for v in expected.values()) or expected!=actual:
        raise ValueError('Workspace changed; refresh and approve the current file revisions')
    contents=[]
    for f in files:
        path=check_path(f['path'])
        detail=read(conn,job_id,path,f['revision'])
        data=check_body(detail['body'])
        if hashlib.sha256(data).hexdigest()!=detail['sha256']:
            raise ValueError('File integrity check failed')
        contents.append((path,data))
    base=safe_dir(Path(root)/'workspace')
    project=safe_dir(base/job_id)
    exports=safe_dir(project/'exports')
    export_id=uuid.uuid4().hex
    pending=exports/('.pending-'+export_id)
    pending.mkdir() # must not exist
    for path,data in contents:
        parent=pending
        parts=path.split('/')
        for part in parts[:-1]: parent=safe_dir(parent/part)
        with (parent/parts[-1]).open('xb') as file: file.write(data)
    final=exports/export_id
    if final.exists(): raise ValueError('Export destination already exists')
    pending.rename(final)
    return {'export_id':export_id,'directory':str(final),'file_count':len(contents),'revisions':actual}
