import json
import sqlite3
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from core import knowledge, workflow, monitor, runtime_binding, collaboration, workspace_v12, git_review_v13, testing_v14, memory_v15, delegation_v16, repair_v17, pipeline_v18
from runtime import provider
from core import security_v09 as security, operations_v19

ROOT = Path(__file__).resolve().parents[1]
DB = ROOT / 'data' / 'coreadx_v03.sqlite3'


def now():
    return datetime.now(timezone.utc).isoformat()


class TaskManager:
    def __init__(self, path=DB):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute('PRAGMA journal_mode=WAL')
            conn.executescript('''
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY, request TEXT NOT NULL,
                    status TEXT NOT NULL, created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL, report TEXT, error TEXT
                );
                CREATE TABLE IF NOT EXISTS tasks (
                    job_id TEXT NOT NULL REFERENCES jobs(id),
                    agent TEXT NOT NULL, description TEXT NOT NULL,
                    position INTEGER NOT NULL, status TEXT NOT NULL,
                    output TEXT, error TEXT, PRIMARY KEY(job_id, agent)
                );
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL REFERENCES jobs(id),
                    time TEXT NOT NULL, message TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS event_job ON events(job_id, id);
            ''')
            knowledge.init(conn)
            workflow.init(conn)
            monitor.init(conn)
            runtime_binding.init(conn)
            collaboration.init(conn)
            workspace_v12.init(conn)
            git_review_v13.init(conn)
            testing_v14.init(conn)
            memory_v15.init(conn)
            delegation_v16.init(conn)
            repair_v17.init(conn)
            pipeline_v18.init(conn)
            operations_v19.init(conn)

    @contextmanager
    def connect(self):
        conn = sqlite3.connect(self.path, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute('PRAGMA foreign_keys=ON')
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    @staticmethod
    def event(conn, job_id, message):
        conn.execute('INSERT INTO events(job_id,time,message) VALUES(?,?,?)',
                     (job_id, now(), message))

    def create(self, request, knowledge_ids=None, mode="standard", binding=None, memory_approval=None):
        security.scan(request)
        if mode not in ("standard", "engineering", "delegation"):
            raise ValueError("Invalid workflow mode")
        job_id = uuid.uuid4().hex
        stamp = now()
        with self.connect() as conn:
            conn.execute('INSERT INTO jobs(id,request,status,created_at,updated_at) VALUES(?,?,?,?,?)',
                         (job_id, request, 'planning', stamp, stamp))
            runtime_binding.save(conn, job_id, provider.HERMES if binding is None else binding)
            knowledge.snapshot(conn, job_id, [] if knowledge_ids is None else knowledge_ids)
            memory_v15.snapshot(conn, job_id, request, memory_approval)
            if memory_approval is not None:
                self.event(conn,job_id,'Founder approved retrieved memory snapshot')
            if mode == 'engineering':
                conn.execute('INSERT INTO job_workflow(job_id,mode) VALUES(?,?)', (job_id, mode))
                for i, task in enumerate(workflow.tasks()):
                    conn.execute('INSERT INTO tasks(job_id,agent,description,position,status) VALUES(?,?,?,?,?)',
                                 (job_id, task['agent'], task['task'], i, 'pending'))
                conn.execute("UPDATE jobs SET status='awaiting_approval' WHERE id=?", (job_id,))
                self.event(conn, job_id, 'Engineering workflow created locally; approve each stage separately')
            else:
                if mode == 'delegation': delegation_v16.create(conn, job_id)
                self.event(conn, job_id, 'Adrian: planning requested')
            if knowledge_ids:
                self.event(conn, job_id, f'Founder attached {len(knowledge_ids)} knowledge entries')
        return job_id

    def add_knowledge(self, data):
        for key in ("title", "category", "body"):
            if isinstance(data.get(key), str): security.scan(data[key])
        with self.connect() as conn:
            return knowledge.add(conn, data)

    def search_knowledge(self, query=""):
        with self.connect() as conn:
            return knowledge.search(conn, query)

    def list(self):
        with self.connect() as conn:
            return [dict(r) for r in conn.execute('''SELECT j.id,j.request,j.status,j.created_at,j.updated_at,
                CASE WHEN EXISTS(SELECT 1 FROM job_delegation_v16 d WHERE d.job_id=j.id) THEN 'delegation'
                ELSE COALESCE((SELECT mode FROM job_workflow w WHERE w.job_id=j.id),'standard') END AS mode,
                COALESCE((SELECT provider FROM job_runtime r WHERE r.job_id=j.id),'hermes') AS provider,
                COALESCE((SELECT model FROM job_runtime r WHERE r.job_id=j.id),'profile-managed') AS model,
                (SELECT COUNT(*) FROM tasks t WHERE t.job_id=j.id) AS total,
                (SELECT COUNT(*) FROM tasks t WHERE t.job_id=j.id AND t.status='completed') AS done
                FROM jobs j ORDER BY j.created_at DESC LIMIT 200''')]

    def get(self, job_id):
        with self.connect() as conn:
            conn.execute('BEGIN')
            row = conn.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row is None:
                raise KeyError('Job not found')
            job = dict(row)
            job['mode'] = workflow.mode(conn, job_id)
            if job['mode'] == 'delegation': job['delegation'] = delegation_v16.read(conn, job_id)
            job['runtime'] = runtime_binding.get(conn, job_id)
            job['tasks'] = [dict(r) for r in conn.execute(
                'SELECT agent,description AS task,status,output,error FROM tasks WHERE job_id=? ORDER BY position', (job_id,))]
            job['events'] = [dict(r) for r in conn.execute(
                'SELECT time,message FROM events WHERE job_id=? ORDER BY id DESC LIMIT 100', (job_id,))]
            job['knowledge'] = knowledge.for_job(conn, job_id)
            job['memory'] = memory_v15.for_job(conn, job_id)
            job['collaboration_notes'] = collaboration.notes(conn, job_id)
            return job

    def add_collaboration_note(self, job_id, recipient, body):
        with self.connect() as conn:
            note = collaboration.add(conn, job_id, recipient, body)
            self.event(conn, job_id, f'Founder saved a collaboration note for {recipient}')
            return note

    def set_plan(self, job_id, tasks):
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if delegation_v16.exists(conn, job_id):
                tasks = delegation_v16.save(conn, job_id, tasks)
            changed = conn.execute("UPDATE jobs SET status='awaiting_approval',updated_at=?,error=NULL WHERE id=? AND status='planning'", (now(), job_id)).rowcount
            if changed != 1:
                raise ValueError('Job is not planning')
            for i, task in enumerate(tasks):
                conn.execute('INSERT INTO tasks(job_id,agent,description,position,status) VALUES(?,?,?,?,?)',
                             (job_id, task['agent'], task['task'], i, 'pending'))
            self.event(conn, job_id, 'Plan ready; founder approval required')

    def transition(self, job_id, allowed, status, message):
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            row = conn.execute('SELECT status FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row is None:
                raise KeyError('Job not found')
            if row['status'] not in allowed:
                raise ValueError('Action not allowed for status: ' + row['status'])
            conn.execute('UPDATE jobs SET status=?,updated_at=?,error=NULL WHERE id=?', (status, now(), job_id))
            self.event(conn, job_id, message)

    def set_task(self, job_id, agent, status, output=None, error=None):
        with self.connect() as conn:
            if conn.execute('UPDATE tasks SET status=?,output=?,error=? WHERE job_id=? AND agent=?',
                            (status, output, error, job_id, agent)).rowcount != 1:
                raise KeyError('Task not found')
            conn.execute('UPDATE jobs SET updated_at=? WHERE id=?', (now(), job_id))
            self.event(conn, job_id, f'{agent}: {status}')

    def complete_stage(self, job_id, agent, output):
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            if conn.execute("UPDATE tasks SET status='completed',output=?,error=NULL WHERE job_id=? AND agent=? AND status='running'", (output,job_id,agent)).rowcount != 1:
                raise ValueError('Stage is not running')
            if conn.execute("UPDATE jobs SET status='awaiting_approval',updated_at=?,error=NULL WHERE id=? AND status='running'", (now(),job_id)).rowcount != 1:
                raise ValueError('Workflow is not running')
            self.event(conn, job_id, f'{agent}: completed; founder approval required for next step')

    def finish(self, job_id, status, report=None, error=None):
        with self.connect() as conn:
            conn.execute('UPDATE jobs SET status=?,report=?,error=?,updated_at=? WHERE id=?',
                         (status, report, error, now(), job_id))
            self.event(conn, job_id, 'Project: ' + status)

    def recover(self):
        with self.connect() as conn:
            conn.execute('BEGIN IMMEDIATE')
            monitor.recover(conn)
            testing_v14.recover(conn)
            repair_v17.recover(conn)
            for row in conn.execute("SELECT id,status FROM jobs WHERE status IN ('planning','running')").fetchall():
                job_id = row['id']
                status = 'planning_failed' if row['status'] == 'planning' else 'interrupted'
                conn.execute('UPDATE jobs SET status=?,error=?,updated_at=? WHERE id=?',
                             (status, 'Previous server stopped. Confirm old agent requests have ended before retrying.', now(), job_id))
                conn.execute("UPDATE tasks SET status='interrupted' WHERE job_id=? AND status='running'", (job_id,))
                self.event(conn, job_id, 'Recovered after server restart; no automatic retry')


def legacy_jobs():
    jobs = []
    for path in sorted((ROOT / 'data' / 'jobs').glob('*.json'), key=lambda p:p.name):
        try:
            if path.stat().st_size > 5_000_000:
                continue
            obj = json.loads(path.read_text(encoding='utf-8-sig'))
            jobs.append({k:obj.get(k) for k in ('id','request','status','updated_at','report','error','tasks','results')})
        except (OSError, ValueError, AttributeError):
            continue
    return jobs[-200:]


def legacy_active():
    # Do not truncate the safety check to the visible history list.
    for path in (ROOT / 'data' / 'jobs').glob('*.json'):
        try:
            if path.stat().st_size > 5_000_000:
                return True
            obj = json.loads(path.read_text(encoding='utf-8-sig'))
            if not isinstance(obj, dict) or obj.get('status') in ('planning','running'):
                return True
        except (OSError, ValueError):
            return True
    return False
