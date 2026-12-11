"""Local preflight and explicit offline SQLite maintenance. No AI calls or code execution."""
import argparse
import contextlib
import json
import os
from pathlib import Path
import shutil
import sqlite3
import sys
import time
import uuid
from datetime import datetime, timezone

from core import security_v09 as security, testing_v14 as testing
from runtime import provider

VERSION = '1.9.0'
INDEXES = (
    ('v19_jobs_created', 'jobs(created_at DESC)'),
    ('v19_tasks_job_position', 'tasks(job_id,position)'),
    ('v19_calls_status', 'runtime_calls(status,id)'),
    ('v19_repairs_job_created', 'repairs_v17(job_id,created_at DESC)'),
    ('v19_tests_cleanup', 'test_runs_v14(cleanup_pending) WHERE cleanup_pending=1'),
)


def init(conn):
    for name, target in INDEXES:
        conn.execute('CREATE INDEX IF NOT EXISTS '+name+' ON '+target)


@contextlib.contextmanager
def readonly(path):
    path = Path(path).resolve()
    if not path.is_file():
        raise ValueError('SQLite database not found')
    with contextlib.closing(sqlite3.connect(path.as_uri()+'?mode=ro', uri=True, timeout=5)) as conn:
        conn.execute('PRAGMA query_only=ON')
        yield conn


def verify(conn, full=False):
    integrity = conn.execute('PRAGMA integrity_check' if full else 'PRAGMA quick_check').fetchall()
    # Only status, not row data, is exposed by the diagnostics API.
    return integrity == [('ok',)] and conn.execute('PRAGMA foreign_key_check').fetchone() is None


def active_records(conn):
    conditions = {
        'jobs': "status IN ('planning','running')",
        'runtime_calls': "status='running'",
        'repairs_v17': "status='generating'",
        'test_runs_v14': "status='running' OR cleanup_pending=1",
    }
    return {table: conn.execute('SELECT COUNT(*) FROM '+table+' WHERE '+clause).fetchone()[0]
            for table, clause in conditions.items()}


def check_docker(probe=False):
    if not shutil.which('docker.exe' if os.name == 'nt' else 'docker'):
        return 'blocked', 'Docker CLI not found in Core PATH. Install/start Docker Desktop, then restart Core.'
    if not probe:
        return 'unverified', 'Docker CLI found; daemon and local image have not been checked.'
    docker = None
    try:
        docker = testing.Docker()
        if docker.checked(['info','--format','{{.OSType}}'], timeout=5) != 'linux':
            return 'blocked', 'Docker daemon must use Linux containers.'
        docker.image()
        return 'pass', 'Local Linux daemon and approved image metadata available; real isolation test still required.'
    except (ValueError, OSError, RuntimeError, TimeoutError):
        return 'blocked', 'Cannot verify local daemon/image. Start Docker Desktop and pull python:3.14-slim manually.'
    finally:
        if docker is not None:
            docker.close()


def report(path, root, legacy_blocked=False, core_active=False, probe_docker=False):
    started = time.monotonic()
    root, path = Path(root), Path(path)
    checks = []
    def add(name, status, detail):
        checks.append({'name':name,'status':status,'detail':detail})
    add('Python', 'pass', '.'.join(map(str,sys.version_info[:3]))+'; running interpreter, not a version requirement.')
    counts = None
    indexes = None
    try:
        with readonly(path) as conn:
            conn.execute('BEGIN')
            ok = verify(conn)
            counts = active_records(conn)
            present = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='index'")}
            indexes = sum(name in present for name,_ in INDEXES)
        add('SQLite integrity', 'pass' if ok else 'blocked', 'Quick check and foreign keys '+('passed.' if ok else 'require recovery.'))
        add('Query indexes', 'pass' if indexes==len(INDEXES) else 'warning', f'{indexes}/{len(INDEXES)} v1.9 indexes present.')
        busy = core_active or any(counts.values())
        add('Execution records', 'busy' if busy else 'pass', 'Active or unresolved records exist.' if busy else 'No recorded active calls or pending cleanup.')
    except (OSError, sqlite3.Error, ValueError):
        add('SQLite integrity','blocked','Could not read database/schema; do not release or run maintenance until diagnosed.')
    add('Legacy jobs','blocked' if legacy_blocked else 'pass','Unresolved legacy records.' if legacy_blocked else 'No recorded legacy blockers.')
    policy = security.status()
    add('Security policy','blocked' if not policy['valid'] or policy['paused'] else 'pass', 'Policy invalid or paused.' if not policy['valid'] or policy['paused'] else 'Policy valid; '+policy['mode']+'.')
    try:
        agents = provider.read_agents()
        add('Agent registry','pass',f'{len(agents)} registered profiles; live responses not checked.')
    except (OSError, ValueError, KeyError, TypeError, RuntimeError):
        add('Agent registry','blocked','Registry missing or invalid.')
    try:
        configured = [x['provider'] for x in provider.configured_options() if x['ready'] and x['provider'] in policy['effective_providers']]
        add('Runtime configuration','unverified' if configured else 'blocked', ('Configured: '+', '.join(configured)+'. Live model calls not checked.') if configured else 'No configured, policy-permitted runtime.')
    except (OSError, ValueError, KeyError, RuntimeError):
        add('Runtime configuration','blocked','Could not read runtime configuration.')
    status, detail = check_docker(probe_docker)
    add('Docker testing',status,detail)
    add('Local Git','pass' if shutil.which('git') else 'blocked','Git CLI presence only.')
    add('GitHub CLI','unverified' if shutil.which('gh') else 'warning','CLI presence only; account and repository access not checked.' if shutil.which('gh') else 'Optional for local work; required for GitHub publication.')
    add('Release gate','pass','Core API publication and Draft PR require a test-gated Pipeline release. Local commits remain available.')
    try:
        free = shutil.disk_usage(root).free
        add('Disk space','pass' if free>=512*1024*1024 else 'warning',f'{free//(1024*1024)} MiB free; 512 MiB is an advisory threshold, not an installer requirement.')
    except OSError:
        add('Disk space','warning','Unable to measure free space.')
    add('Windows end-to-end','unverified','Installed EXE, real Hermes/model calls, Docker isolation and GitHub test repository must be checked manually.')
    return {'version':VERSION,'checks':checks,'counts':counts,'elapsed_ms':round((time.monotonic()-started)*1000),
            'local_blockers':sum(x['status']=='blocked' for x in checks), 'production_certified':False}


def maintenance(path, root, action):
    """Caller must hold the Core instance lock and verify other clients stopped."""
    if action not in ('backup','optimize'):
        raise ValueError('Unsupported maintenance action')
    path, root = Path(path).resolve(), Path(root).resolve()
    target = root/'backups'/('maintenance_v19_'+datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8])
    with readonly(path) as source:
        if any(active_records(source).values()):
            raise ValueError('Active or unresolved records: finish or recover them before maintenance')
        if not verify(source, full=True):
            raise ValueError('Source database integrity check failed')
        target.mkdir(parents=True, exist_ok=False)
        out=target/path.name
        try:
            with contextlib.closing(sqlite3.connect(out)) as dest:
                source.backup(dest)
                if not verify(dest, full=True):
                    raise ValueError('Backup database integrity check failed')
        except BaseException:
            # Remove only this invocation's incomplete backup.
            shutil.rmtree(target)
            raise
    if action == 'optimize':
        with contextlib.closing(sqlite3.connect(path,timeout=5)) as conn:
            conn.execute('PRAGMA foreign_keys=ON')
            with conn:
                init(conn)
                conn.execute('PRAGMA optimize')
            if not verify(conn, full=True):
                raise ValueError('Post-maintenance check failed; verified backup remains at '+str(out))
    return {'version':VERSION,'action':action,'backup':str(out),'integrity':'ok','scope':'SQLite only; not a full workspace backup'}


def main():
    from core.task_manager import DB, ROOT, legacy_active
    from core.api_server import instance_lock
    parser=argparse.ArgumentParser(description='COREADX local diagnostics and offline database maintenance')
    parser.add_argument('action',choices=['diagnose','backup','optimize'])
    parser.add_argument('--probe-docker',action='store_true')
    args=parser.parse_args()
    if args.action=='diagnose':
        result=report(DB,ROOT,legacy_blocked=legacy_active(),probe_docker=args.probe_docker)
    else:
        with instance_lock():
            if legacy_active(): raise SystemExit('Unresolved legacy jobs; maintenance blocked.')
            result=maintenance(DB,ROOT,args.action)
    print(json.dumps(result,ensure_ascii=False,indent=2))

if __name__=='__main__':
    main()
