"""Local, read-only dashboard queries and minimal runtime-call telemetry.
A successful call is not evidence that a task, test or deployment succeeded.
No prompts, outputs, tokens, secrets, or raw exception messages are collected here.
"""
import asyncio
from core import security_v09 as security
from runtime.async_hermes_adapter import HermesInterrupted
import time
from datetime import datetime, timezone

VERSION = '0.7.0'
AGENTS = ('adrian','olivia','chloe','daniel','ethan','grace','ryan')
PHASES = ('planning','specialist','final_review')


def now():
    return datetime.now(timezone.utc).isoformat()


def init(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS runtime_calls (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        job_id TEXT NOT NULL REFERENCES jobs(id),
        agent TEXT NOT NULL,
        phase TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('running','succeeded','failed','interrupted')),
        started_at TEXT NOT NULL,
        finished_at TEXT,
        elapsed_ms INTEGER,
        error_kind TEXT
    )''')
    conn.execute('CREATE INDEX IF NOT EXISTS runtime_calls_agent ON runtime_calls(agent, id)')
    conn.execute('CREATE INDEX IF NOT EXISTS runtime_calls_job ON runtime_calls(job_id, id)')


def recover(conn):
    # After a crash the true end time is unknown; never fabricate elapsed time.
    conn.execute("UPDATE runtime_calls SET status='interrupted',finished_at=NULL,elapsed_ms=NULL,error_kind='Server restart' WHERE status='running'")


def start(db, job_id, agent, phase, policy=None):
    if agent not in AGENTS or phase not in PHASES:
        raise ValueError('Unknown telemetry agent or phase')
    with db.connect() as conn:
        conn.execute("BEGIN IMMEDIATE")
        if policy is not None:
            security.quota(conn, job_id, policy)
        cur = conn.execute("INSERT INTO runtime_calls(job_id,agent,phase,status,started_at) VALUES(?,?,?,'running',?)", (job_id,agent,phase,now()))
        return cur.lastrowid


def finish(db, call_id, status, elapsed_ms, error_kind=None):
    with db.connect() as conn:
        changed = conn.execute("UPDATE runtime_calls SET status=?,finished_at=?,elapsed_ms=?,error_kind=? WHERE id=? AND status='running'",
                               (status,now(),elapsed_ms,error_kind,call_id)).rowcount
        if changed != 1:
            raise RuntimeError('Runtime call record is not active')


async def execute(db, runtime, job_id, agent, phase, prompt, timeout):
    policy = security.require_provider(db.get(job_id)["runtime"]["provider"])
    security.check_prompt(prompt, policy)
    call_id = start(db,job_id,agent,phase,policy)
    begin = time.monotonic()
    def elapsed():
        return max(0,round((time.monotonic()-begin)*1000))
    try:
        output = await runtime.execute(agent,prompt,timeout)
        security.check_output(output, policy)
    except BaseException as exc:
        if isinstance(exc, HermesInterrupted):
            status,kind = 'interrupted','Hermes interruption'
        elif isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
            status,kind = 'interrupted','Cancelled'
        elif isinstance(exc, security.PolicyError):
            status,kind = 'failed','Policy rejection'
        elif isinstance(exc, TimeoutError):
            status,kind = 'failed','Timeout'
        else:
            status,kind = 'failed','Runtime error'
        try:
            finish(db,call_id,status,elapsed(),kind)
        except Exception:
            # Preserve the original failure; restart recovery handles an orphaned row.
            pass
        raise
    finish(db,call_id,'succeeded',elapsed())
    return output


def summary(db):
    with db.connect() as conn:
        conn.execute('BEGIN')
        task_rows = conn.execute('''SELECT agent,status,COUNT(*) AS n FROM tasks GROUP BY agent,status''').fetchall()
        job_rows = conn.execute('SELECT status,COUNT(*) AS n FROM jobs GROUP BY status').fetchall()
        rows = conn.execute('''SELECT agent,COUNT(*) AS calls,
            SUM(status='succeeded') AS succeeded,SUM(status='failed') AS failed,
            SUM(status='interrupted') AS interrupted,SUM(status='running') AS running,
            AVG(CASE WHEN status='succeeded' THEN elapsed_ms END) AS avg_success_ms
            FROM runtime_calls GROUP BY agent''').fetchall()
        recent = [dict(r) for r in conn.execute('''SELECT c.id,c.job_id,c.agent,c.phase,c.status,c.started_at,c.finished_at,c.elapsed_ms,c.error_kind,
            COALESCE(r.provider,'hermes') AS provider,COALESCE(r.model,'profile-managed') AS model
            FROM runtime_calls c LEFT JOIN job_runtime r ON r.job_id=c.job_id ORDER BY c.id DESC LIMIT 30''')]
        live = [dict(r) for r in conn.execute("SELECT c.id,c.job_id,c.agent,c.phase,c.status,c.started_at,COALESCE(r.provider,'hermes') AS provider,COALESCE(r.model,'profile-managed') AS model FROM runtime_calls c LEFT JOIN job_runtime r ON r.job_id=c.job_id WHERE c.status='running' ORDER BY c.id")]
    tasks = {a:{} for a in AGENTS}
    for r in task_rows:
        if r['agent'] in tasks:
            tasks[r['agent']][r['status']] = r['n']
    calls = {r['agent']:dict(r) for r in rows}
    agents=[]
    for agent in AGENTS:
        counts=tasks[agent]
        c=calls.get(agent,{})
        success=c.get('succeeded',0)
        failed=c.get('failed',0)
        denom=success+failed
        agents.append({'agent':agent,'tasks_total':sum(counts.values()),
                       **{'tasks_'+s:counts.get(s,0) for s in ('completed','failed','pending','running','interrupted')},
                       **{s:c.get(s,0) for s in ('calls','succeeded','failed','interrupted','running')},
                       'success_rate':round(100*success/denom,1) if denom else None,
                       'avg_success_ms':round(c['avg_success_ms']) if c.get('avg_success_ms') is not None else None})
    current=datetime.now(timezone.utc)
    for row in live:
        row['elapsed_ms']=max(0,round((current-datetime.fromisoformat(row['started_at'])).total_seconds()*1000))
    return {'version':VERSION,'as_of':current.isoformat(),
            'scope':'All SQLite tasks; runtime calls recorded since v0.7 only. Legacy JSON excluded.',
            'jobs':{r['status']:r['n'] for r in job_rows},'agents':agents,
            'totals':{s:sum(a[s] for a in agents) for s in ('calls','succeeded','failed','interrupted','running')},
            'live':live,'recent':recent}
