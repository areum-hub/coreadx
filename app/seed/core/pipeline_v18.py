"""Approval-driven engineering pipeline. No implicit model calls, tests or publication."""
from core import workspace_v12 as ws, testing_v14 as tests, git_review_v13 as git, security_v09 as security

VERSION = '1.8.0'


def init(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS pipeline_releases_v18 (
       job_id TEXT NOT NULL REFERENCES jobs(id), local_sha TEXT NOT NULL,
       snapshot_id TEXT NOT NULL, test_id TEXT NOT NULL REFERENCES test_runs_v14(id),
       review_id TEXT NOT NULL, note TEXT NOT NULL, created_at TEXT NOT NULL,
       PRIMARY KEY(job_id, local_sha, snapshot_id, test_id))''')


def latest_test(conn, job):
    row = conn.execute('SELECT id FROM test_runs_v14 WHERE job_id=? ORDER BY started_at DESC,rowid DESC LIMIT 1', (job,)).fetchone()
    return tests.detail(conn,job,row['id']) if row else None


def inspect(conn, job):
    ws.require_job(conn,job)
    status=conn.execute('SELECT status FROM jobs WHERE id=?',(job,)).fetchone()['status']
    files=ws.list_files(conn,job)
    tasks=[dict(x) for x in conn.execute('SELECT agent,status FROM tasks WHERE job_id=? ORDER BY position',(job,))]
    last=latest_test(conn,job)
    current=None; issue=None
    try: current,_,_=tests.snapshot(conn,job)
    except ValueError as exc: issue=str(exc)
    pending=tests.unresolved(conn)
    exact=bool(current and last and last['snapshot_id']==current)
    passed=bool(exact and last['status']=='passed' and last['exit_code']==0 and not last['cleanup_pending'] and last['profile']==tests.PROFILE)
    repairs=[dict(x) for x in conn.execute('SELECT id,path,status,run_id,snapshot_id,applied_revision FROM repairs_v17 WHERE job_id=? ORDER BY created_at DESC LIMIT 10',(job,))]
    proposals=[r for r in repairs if exact and r['run_id']==last['id'] and r['snapshot_id']==current and r['status']=='proposed']
    if pending: stage='cleanup_required'
    elif status!='completed': stage='planning'
    elif not current: stage='workspace'
    elif not exact: stage='test_required'
    elif passed: stage='review_required'
    elif last['status']=='failed' and proposals: stage='repair_review'
    elif last['status']=='failed': stage='repair_required'
    else: stage='test_required'
    records=[dict(r) for r in conn.execute('SELECT local_sha,snapshot_id,test_id,created_at FROM pipeline_releases_v18 WHERE job_id=? AND snapshot_id=? AND test_id=? ORDER BY created_at DESC LIMIT 5',(job,current,last['id'] if last else None))] if passed else []
    return {'release_records':records,'version':VERSION,'job_id':job,'project_status':status,'tasks':tasks,'files':files,
            'snapshot_id':current,'snapshot_issue':issue,'latest_test':last,'exact_test':exact,
            'passed':passed,'cleanup_pending':pending,'repairs':repairs,'proposals':proposals,'stage':stage}


def require_pass(conn, job, data):
    if data.get('approved') is not True: raise ValueError('Explicit pipeline approval required')
    if security.load()['paused']: raise ValueError('Execution paused by local security policy')
    state=inspect(conn,job)
    if state['stage']!='review_required': raise ValueError('Complete project work and pass a fresh test for the current workspace with verified cleanup')
    if data.get('snapshot_id')!=state['snapshot_id'] or data.get('test_id')!=state['latest_test']['id']:
        raise ValueError('Approved test or workspace changed; review the pipeline again')
    return state


def release_review(conn,root,job):
    state=inspect(conn,job)
    if state['stage']!='review_required': raise ValueError('Current workspace does not have an eligible passing test')
    review=git.review(conn,root,job)
    row=None
    if review['head'] and not review['changes']:
        row=conn.execute('''SELECT * FROM pipeline_releases_v18 WHERE job_id=? AND local_sha=? AND snapshot_id=? AND test_id=?''',
                         (job,review['head'],state['snapshot_id'],state['latest_test']['id'])).fetchone()
    return {'snapshot_id':state['snapshot_id'],'test_id':state['latest_test']['id'],'git':review,'verified_release':dict(row) if row else None}


def commit(conn,root,job,data):
    state=require_pass(conn,job,data)
    review=git.review(conn,root,job)
    if review['review_id']!=data.get('review_id'): raise ValueError('Git review changed; refresh before approval')
    note=git.text(data.get('note'),'review note',2000)
    if review['changes']:
        result=git.commit(conn,root,job,data)
        sha=result['sha']
    else:
        sha,_,_=git.committed(conn,root,job)
    existing=conn.execute('SELECT 1 FROM pipeline_releases_v18 WHERE job_id=? AND local_sha=? AND snapshot_id=? AND test_id=?',
                          (job,sha,state['snapshot_id'],state['latest_test']['id'])).fetchone()
    if existing: raise ValueError('This commit and test are already recorded')
    conn.execute('INSERT INTO pipeline_releases_v18 VALUES(?,?,?,?,?,?,?)',
                 (job,sha,state['snapshot_id'],state['latest_test']['id'],review['review_id'],note,ws.stamp()))
    return {'sha':sha,'snapshot_id':state['snapshot_id'],'test_id':state['latest_test']['id'],'new_commit':bool(review['changes'])}


def remote(conn,root,job,action,data):
    state=require_pass(conn,job,data)
    head,_,_=git.committed(conn,root,job)
    if data.get('local_sha')!=head: raise ValueError('Current commit changed; review again')
    row=conn.execute('SELECT 1 FROM pipeline_releases_v18 WHERE job_id=? AND local_sha=? AND snapshot_id=? AND test_id=?',
                     (job,head,state['snapshot_id'],state['latest_test']['id'])).fetchone()
    if not row: raise ValueError('Approve a pipeline release record for this exact commit and test first')
    if action=='preview': return git.remote_preview(conn,root,job,data.get('repo'))
    if action=='publish': return git.publish(conn,root,job,data)
    if action=='pr': return git.draft_pr(conn,root,job,data)
    raise ValueError('Unknown pipeline action')
