"""Immutable per-project runtime choice; historical jobs stay Hermes."""
from runtime import provider


def init(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS job_runtime (
        job_id TEXT PRIMARY KEY REFERENCES jobs(id),
        provider TEXT NOT NULL, model TEXT NOT NULL)''')


def save(conn, job_id, binding):
    b=provider.normalize(binding)
    conn.execute('INSERT INTO job_runtime(job_id,provider,model) VALUES(?,?,?)', (job_id,b['provider'],b['model']))


def get(conn, job_id):
    row=conn.execute('SELECT provider,model FROM job_runtime WHERE job_id=?',(job_id,)).fetchone()
    return provider.normalize(dict(row)) if row else dict(provider.HERMES)
