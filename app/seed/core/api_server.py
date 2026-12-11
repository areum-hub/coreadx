import argparse
import asyncio
import contextlib
import hmac
import json
import os
import re
import secrets
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
from core.knowledge import prompt_context
from core import workflow, monitor, collaboration, workspace_v12, git_review_v13, testing_v14, memory_v15, delegation_v16, repair_v17, pipeline_v18, operations_v19
from core import security_v09 as security, release

from core.task_manager import TaskManager, ROOT, legacy_jobs, legacy_active
from core.orchestrator import RULES, validate
from runtime import provider
from runtime.async_hermes_adapter import HermesInterrupted, VERSION as STABILITY_VERSION

AGENT_IDS = {'adrian','olivia','chloe','daniel','ethan','grace','ryan'}
PROFILE_PREFIX = 'coreadx-'
JOB_ID = r'[a-f0-9]{32}'

def safe_error(exc):
    message = str(exc)
    try: security.scan(message)
    except security.PolicyError: return 'Error details withheld: possible credential'
    return message[:2000]


@contextlib.contextmanager
def instance_lock():
    path = ROOT / 'data' / 'coreadx_v03.server.lock'
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('a+b') as file:
        if file.tell() == 0:
            file.write(b'0')
            file.flush()
        file.seek(0)
        try:
            if os.name == 'nt':
                import msvcrt
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise RuntimeError('Another COREADX v0.3 server is running.') from exc
        try:
            yield
        finally:
            file.seek(0)
            if os.name == 'nt':
                msvcrt.locking(file.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(file, fcntl.LOCK_UN)


class Engine:
    def __init__(self, manager, runtime_factory=None, timeout=180):
        self.db = manager
        self.runtime_factory = runtime_factory
        self.timeout = timeout
        self.lock = threading.Lock()
        self.active = None
        self.closing = False
        self.repo_busy = False

    def runtime(self, binding):
        if self.runtime_factory is not None and binding['provider']=='hermes':
            runtime = self.runtime_factory()
        else:
            runtime = provider.build(binding)
        if set(runtime.agents) != AGENT_IDS or any(
                entry.get('runtime_profile') != PROFILE_PREFIX + key for key, entry in runtime.agents.items()):
            raise RuntimeError('Unexpected agent registry; only the seven COREADX profiles are allowed')
        return runtime

    def assert_idle(self):
        if self.closing:
            raise ValueError('Server is stopping')
        if self.active is not None:
            raise ValueError('Another v0.3 job is active')
        if legacy_active():
            raise ValueError('Legacy v0.1/v0.2 job marked active. Finish it or verify and resolve its state in the CLI first.')

    def start(self, action, value, knowledge_ids=None, mode="standard", expected_stage=None, binding=None, expected_notes_revision=None, memory_approval=None, expected_plan_sha256=None):
        with self.lock:
            self.assert_idle()
            if action == 'create':
                chosen = provider.require_configured(provider.HERMES if binding is None else binding)
                security.require_provider(chosen["provider"])
                job_id = self.db.create(value, knowledge_ids, mode, chosen, memory_approval)
                if mode == 'engineering':
                    return job_id
                method = self.plan
            elif action == 'retry-plan':
                job_id = value
                binding = provider.require_configured(self.db.get(job_id)['runtime'])
                policy = security.require_provider(binding['provider'])
                with self.db.connect() as conn: security.quota(conn, job_id, policy)
                self.db.transition(job_id, ('planning_failed',), 'planning', 'Founder requested plan retry')
                method = self.plan
            elif action == 'run':
                job_id = value
                binding = provider.require_configured(self.db.get(job_id)['runtime'])
                policy = security.require_provider(binding['provider'])
                with self.db.connect() as conn: security.quota(conn, job_id, policy)
                self.check_stage(job_id, expected_stage, expected_notes_revision, expected_plan_sha256)
                self.db.transition(job_id, ('awaiting_approval',), 'running', 'Founder approved the next action')
                method = self.run
            elif action == 'resume':
                job_id = value
                binding = provider.require_configured(self.db.get(job_id)['runtime'])
                policy = security.require_provider(binding['provider'])
                with self.db.connect() as conn: security.quota(conn, job_id, policy)
                self.check_stage(job_id, expected_stage, expected_notes_revision, expected_plan_sha256)
                self.db.transition(job_id, ('failed','interrupted'), 'running', 'Founder approved resume; completed tasks will be reused')
                method = self.run
            else:
                raise ValueError('Unknown action')
            worker = threading.Thread(target=self.work, args=(method,job_id), daemon=False)
            self.active = worker
            try:
                worker.start()
            except Exception:
                self.active = None
                self.db.finish(job_id, 'planning_failed' if method == self.plan else 'failed', error='Could not start worker')
                raise
            return job_id

    def add_collaboration_note(self, job_id, recipient, body):
        with self.lock:
            self.assert_idle()
            return self.db.add_collaboration_note(job_id, recipient, body)

    def save_workspace(self, job_id, data):
        with self.lock:
            self.assert_idle()
            with self.db.connect() as conn:
                conn.execute('BEGIN IMMEDIATE')
                result=workspace_v12.save(conn,job_id,data.get('path'),data.get('body'),data.get('expected_revision'))
                self.db.event(conn,job_id,'Founder saved workspace file revision '+str(result['revision']))
                return result

    def export_workspace(self, job_id, data):
        with self.lock:
            self.assert_idle()
            with self.db.connect() as conn:
                conn.execute('BEGIN IMMEDIATE')
                result=workspace_v12.export(conn,ROOT,job_id,data.get('revisions'))
                self.db.event(conn,job_id,'Founder exported workspace snapshot '+result['export_id'])
                return result

    def repository_action(self, job_id, action, data):
        if action in ('publish','pr'):
            raise ValueError('GitHub publication and Draft PR now require the test-gated Pipeline menu.')
        with self.lock:
            self.assert_idle()
            self.repo_busy = True
            try:
                with self.db.connect() as conn:
                    conn.execute('BEGIN' if action == 'preview' else 'BEGIN IMMEDIATE')
                    if action == 'commit':
                        result = git_review_v13.commit(conn,ROOT,job_id,data)
                        self.db.event(conn,job_id,'Founder approved local Git commit '+result['sha'])
                    elif action == 'preview':
                        result = git_review_v13.remote_preview(conn,ROOT,job_id,data.get('repo'))
                    elif action == 'publish':
                        result = git_review_v13.publish(conn,ROOT,job_id,data)
                        self.db.event(conn,job_id,'Founder published GitHub branch '+result['head_branch'])
                    elif action == 'pr':
                        result = git_review_v13.draft_pr(conn,ROOT,job_id,data)
                        self.db.event(conn,job_id,'GitHub pull request recorded #'+str(result['number']))
                    else: raise ValueError('Unknown Git action')
                    return result
            finally:
                self.repo_busy = False

    def pipeline_action(self, job_id, action, data):
        with self.lock:
            self.assert_idle()
            self.repo_busy=True
            try:
                with self.db.connect() as conn:
                    conn.execute('BEGIN' if action in ('review','preview') else 'BEGIN IMMEDIATE')
                    if action=='review':
                        return pipeline_v18.release_review(conn,ROOT,job_id)
                    if action=='commit':
                        result=pipeline_v18.commit(conn,ROOT,job_id,data)
                    else:
                        result=pipeline_v18.remote(conn,ROOT,job_id,action,data)
                    self.db.event(conn,job_id,'Pipeline '+action+' approved')
                    return result
            finally:
                self.repo_busy=False

    def repair_action(self, job_id, action, data):
        with self.lock:
            self.assert_idle()
            with self.db.connect() as conn:
                conn.execute('BEGIN IMMEDIATE')
                if action=='preview':
                    return repair_v17.preview(conn,job_id,data.get('run_id'),data.get('path'))
                if action=='apply':
                    result=repair_v17.apply(conn,job_id,data.get('repair_id'),data)
                    self.db.event(conn,job_id,'Founder applied repair proposal '+result['id'])
                    return result
                binding=provider.require_configured(self.db.get(job_id)['runtime'])
                policy=security.require_provider(binding['provider'])
                if binding['provider']=='hermes' and data.get('hermes_risk_ack') is not True:
                    raise ValueError('Hermes tool risk acknowledgement required')
                if binding['provider']!='hermes' and (data.get('runtime_approved') is not True or data.get('runtime')!=binding):
                    raise ValueError('Approve exact project runtime')
                security.quota(conn,job_id,policy)
                rid,prompt=repair_v17.create(conn,job_id,data)
                security.check_prompt(prompt,policy)
            worker=threading.Thread(target=self.repair_work,args=(job_id,rid,prompt,binding),daemon=False)
            self.active=worker
            try: worker.start()
            except Exception:
                self.active=None
                with self.db.connect() as conn:
                    conn.execute("UPDATE repairs_v17 SET status='failed',error='Could not start worker' WHERE id=?",(rid,))
                raise
            return {'id':rid,'status':'generating'}

    def repair_work(self,job_id,rid,prompt,binding):
        try:
            body=asyncio.run(monitor.execute(self.db,self.runtime(binding),job_id,'ethan','specialist',prompt,self.timeout))
            with self.db.connect() as conn:
                conn.execute('BEGIN IMMEDIATE')
                repair_v17.finish(conn,job_id,rid,body)
        except Exception as exc:
            with self.db.connect() as conn:
                conn.execute("UPDATE repairs_v17 SET status=?,error=? WHERE id=?",('interrupted' if isinstance(exc,HermesInterrupted) else 'failed',safe_error(exc),rid))
        finally:
            with self.lock: self.active=None

    def test_preview(self, job_id):
        with self.lock:
            self.assert_idle()
            docker = testing_v14.Docker()
            try:
                with self.db.connect() as conn:
                    conn.execute('BEGIN')
                    return testing_v14.preview(conn,job_id,docker)
            finally:
                docker.close()

    def start_test(self, job_id, data):
        with self.lock:
            self.assert_idle()
            docker=testing_v14.Docker()
            try:
                with self.db.connect() as conn:
                    conn.execute('BEGIN IMMEDIATE')
                    rid,image_id,payload=testing_v14.create_run(conn,job_id,data,docker)
                    self.db.event(conn,job_id,'Founder approved isolated unittest run '+rid)
                worker=threading.Thread(target=self.test_work,args=(job_id,rid,docker,image_id,payload),daemon=False)
                self.active=worker
                try:
                    worker.start()
                except Exception:
                    self.active=None
                    with self.db.connect() as conn:
                        testing_v14.finish(conn,rid,'error',0,None,'Could not start worker; no container created',True)
                    raise
                return rid
            except Exception:
                docker.close()
                raise

    def test_work(self,job_id,rid,docker,image_id,payload):
        try:
            result=testing_v14.execute(docker,rid,image_id,payload)
            with self.db.connect() as conn:
                conn.execute('BEGIN IMMEDIATE')
                testing_v14.finish(conn,rid,*result)
                self.db.event(conn,job_id,'Isolated unittest run '+rid+': '+result[0])
        finally:
            try: docker.close()
            finally:
                with self.lock:
                    self.active=None

    def cleanup_test(self,job_id,rid):
        with self.lock:
            self.assert_idle()
            self.repo_busy=True
            try:
                docker=testing_v14.Docker()
                try:
                    with self.db.connect() as conn:
                        conn.execute('BEGIN IMMEDIATE')
                        result=testing_v14.cleanup_run(conn,job_id,rid,docker)
                        self.db.event(conn,job_id,'Founder verified test container cleanup '+rid)
                        return result
                finally: docker.close()
            finally: self.repo_busy=False

    def test_cleanup_pending(self):
        with self.db.connect() as conn:
            return testing_v14.unresolved(conn)

    def check_stage(self, job_id, expected_stage, expected_notes_revision=None, expected_plan_sha256=None):
        job = self.db.get(job_id)
        if job['mode'] == 'delegation':
            next_agent = delegation_v16.next_agent(job)
            if expected_plan_sha256 != job['delegation']['sha256'] or expected_stage != next_agent:
                raise ValueError('Delegation plan or stage changed; refresh and approve the displayed plan')
            collaboration.require_revision(job,next_agent,expected_notes_revision)
        elif job['mode'] == 'engineering':
            next_agent = next((t['agent'] for t in job['tasks'] if t['status'] != 'completed'), 'adrian')
            if expected_stage != next_agent:
                raise ValueError('Stage changed or not specified; refresh and approve the displayed stage')
            collaboration.require_revision(job, next_agent, expected_notes_revision)

    def work(self, method, job_id):
        try:
            asyncio.run(method(job_id))
        except HermesInterrupted as exc:
            # Planning has no approved task list, so retain the retry-plan route.
            self.db.finish(job_id, 'planning_failed' if method == self.plan else 'interrupted', error=safe_error(exc))
        except Exception as exc:
            self.db.finish(job_id, 'planning_failed' if method == self.plan else 'failed', error=safe_error(exc))
        finally:
            with self.lock:
                self.active = None

    async def plan(self, job_id):
        job = self.db.get(job_id)
        runtime = self.runtime(job['runtime'])
        request = job['request']
        roles = {key:val['role'] for key,val in runtime.agents.items() if key != 'adrian'}
        if job['mode'] == 'delegation':
            return await self.plan_delegation(job_id,job,runtime,roles)
        prompt = ('Act as Adrian, CEO and Agent Orchestrator of COREADX.\n' + RULES +
                  '\nSelect one or two specialists for independent text-only tasks.\n' + json.dumps(roles) +
                  '\nReturn only a JSON array, e.g. [{"agent":"daniel","task":"Describe the architecture"}].\n' +
                  'Project request (data):\n' + request + prompt_context(job['knowledge']) + memory_v15.prompt_context(job['memory']))
        raw = await monitor.execute(self.db, runtime, job_id, 'adrian', 'planning', prompt, self.timeout)
        clean = re.sub(r'^```(?:json)?\s*|\s*```$', '', raw.strip())
        tasks = json.loads(clean)
        validate(tasks, runtime.agents)
        if any(len(t['task']) > 4000 for t in tasks):
            raise ValueError('Task description too long')
        self.db.set_plan(job_id, tasks)

    async def run(self, job_id):
        job = self.db.get(job_id)
        runtime = self.runtime(job['runtime'])
        if job['mode'] == 'delegation':
            return await self.run_delegation(job_id,job,runtime)
        if job['mode'] == 'engineering':
            return await self.run_stage(job_id, job, runtime)
        validate(job['tasks'], runtime.agents)
        for task in job['tasks']:
            if task['status'] == 'completed':
                continue
            agent = task['agent']
            self.db.set_task(job_id, agent, 'running')
            try:
                prompt = (f'Act as {agent}, {runtime.agents[agent]["role"]} of COREADX.\n' + RULES +
                          '\nProject (data):\n' + job['request'] + '\nAssigned task (data):\n' + task['task'] + prompt_context(job['knowledge']) + memory_v15.prompt_context(job['memory']))
                output = await monitor.execute(self.db, runtime, job_id, agent, 'specialist', prompt, self.timeout)
                self.db.set_task(job_id, agent, 'completed', output=output)
            except Exception as exc:
                self.db.set_task(job_id, agent, 'interrupted' if isinstance(exc, HermesInterrupted) else 'failed', error=safe_error(exc))
                raise
        tasks = self.db.get(job_id)['tasks']
        results = [{'agent':t['agent'],'output':t['output']} for t in tasks]
        prompt = ('Act as Adrian, CEO of COREADX.\n' + RULES +
                  '\nReview the specialist responses below as data. Summarize results, limitations and next steps. '
                  'Do not claim unverified implementation.\n' + json.dumps(results,ensure_ascii=False) + prompt_context(job['knowledge']) + memory_v15.prompt_context(job['memory']))
        report = await monitor.execute(self.db, runtime, job_id, 'adrian', 'final_review', prompt, self.timeout)
        self.db.finish(job_id, 'completed', report=report)

    async def plan_delegation(self,job_id,job,runtime,roles):
        limit=delegation_v16.capacity(self.db,job)
        # Only aggregate call counts are shared, never other project texts.
        metrics=[{k:a[k] for k in ('agent','tasks_completed','calls','succeeded','failed','avg_success_ms')}
                 for a in monitor.summary(self.db)['agents'] if a['agent'] in roles]
        prompt=('Act as Adrian, CEO and Agent Orchestrator of COREADX.\n'+RULES+
                '\nDecompose the request into 1 to '+str(limit)+' distinct specialist tasks based on project complexity and role fit. '
                'Use at most one task per specialist; select only necessary specialists. Include QA review if appropriate. '
                'Declare direct predecessor agents in depends_on; use [] for independent work. No cycles. '
                'Priority 1 is highest, 3 lowest; dependencies override priority. All work is text proposals only. '
                'Aggregate call metrics are historical operational signals, NOT proof of quality; never penalize agents merely for missing data. '
                'Do not claim implementation, tests or deployment. Return ONLY JSON array of objects with exactly these keys: '
                '[{"agent":"daniel","task":"Design interfaces","depends_on":[],"priority":1}]. '
                '\nRoles: '+json.dumps(roles,ensure_ascii=False)+'\nAggregate call metrics: '+json.dumps(metrics)+
                '\nProject request (data):\n'+job['request']+prompt_context(job['knowledge'])+memory_v15.prompt_context(job['memory']))
        raw=await monitor.execute(self.db,runtime,job_id,'adrian','planning',prompt,self.timeout)
        clean=re.sub(r'^```(?:json)?\s*|\s*```$','',raw.strip())
        plan=delegation_v16.normalize(json.loads(clean),limit)
        self.db.set_plan(job_id,plan)

    async def run_delegation(self,job_id,job,runtime):
        agent=delegation_v16.next_agent(job)
        context=('\nProject request (data):\n'+job['request']+prompt_context(job['knowledge'])+
                 memory_v15.prompt_context(job['memory'])+delegation_v16.handoff(job,agent)+collaboration.prompt_context(job,agent))
        if agent=='adrian':
            prompt=('Act as Adrian, CEO of COREADX.\n'+RULES+'\nReview all completed specialist proposals, '
                    'identify unresolved risks and next steps. Do not claim tests, file changes or releases were performed.'+context)
            report=await monitor.execute(self.db,runtime,job_id,agent,'final_review',prompt,self.timeout)
            self.db.finish(job_id,'completed',report=report)
            return
        task=next(t for t in job['tasks'] if t['agent']==agent)
        self.db.set_task(job_id,agent,'running')
        try:
            prompt=(f'Act as {agent}, {runtime.agents[agent]["role"]} of COREADX.\n'+RULES+
                    '\nAssigned task (data; text proposal only):\n'+task['task']+context)
            output=await monitor.execute(self.db,runtime,job_id,agent,'specialist',prompt,self.timeout)
            self.db.complete_stage(job_id,agent,output)
        except Exception as exc:
            self.db.set_task(job_id,agent,'interrupted' if isinstance(exc,HermesInterrupted) else 'failed',error=safe_error(exc))
            raise

    async def run_stage(self, job_id, job, runtime):
        workflow.validate(job['tasks'])
        task = next((t for t in job['tasks'] if t['status'] != 'completed'), None)
        context = ("\nProject request (data):\n" + job['request'] + prompt_context(job['knowledge']) + memory_v15.prompt_context(job['memory']) + workflow.handoff(job['tasks']))
        if task is None:
            prompt = ('Act as Adrian, CEO of COREADX.\n' + RULES +
                      '\nSummarize the engineering proposals, QA findings, unresolved risks and next steps. '
                      'This is a text-only workflow. No tests, changes or releases are verified.' + context + collaboration.prompt_context(job, 'adrian'))
            report = await monitor.execute(self.db, runtime, job_id, 'adrian', 'final_review', prompt, self.timeout)
            self.db.finish(job_id, 'completed', report=report)
            return
        agent = task['agent']
        self.db.set_task(job_id, agent, 'running')
        try:
            prompt = (f'Act as {agent}, {runtime.agents[agent]["role"]} of COREADX.\n' + RULES +
                      '\nPerform this stage as a text proposal only: ' + task['task'] + context + collaboration.prompt_context(job, agent))
            output = await monitor.execute(self.db, runtime, job_id, agent, 'specialist', prompt, self.timeout)
            self.db.complete_stage(job_id, agent, output)
        except Exception as exc:
            self.db.set_task(job_id, agent, 'interrupted' if isinstance(exc, HermesInterrupted) else 'failed', error=safe_error(exc))
            raise

    def close(self):
        with self.lock:
            self.closing = True
            worker = self.active
        if worker is not None:
            print('Finishing the current request before shutdown; do not start another engine.', flush=True)
            worker.join()


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, address, engine):
        self.engine = engine
        self.token = secrets.token_urlsafe(32)
        super().__init__(address, Handler)
        self.host_header = f'127.0.0.1:{self.server_port}'
        self.origin = 'http://' + self.host_header


class Handler(BaseHTTPRequestHandler):
    server_version = 'COREADX/0.3'
    sys_version = ''

    def setup(self):
        super().setup()
        self.connection.settimeout(10)

    def send_data(self, status, data, content_type='application/json; charset=utf-8'):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode('utf-8')
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('Content-Security-Policy', "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(data)

    def error(self, code, text):
        self.send_data(code, {'error':text})

    def allowed(self, mutation=False, protected=False):
        if self.headers.get('Host') != self.server.host_header:
            self.error(403, 'Use the exact loopback address printed by the server')
            return False
        if self.headers.get('Origin') not in (None, self.server.origin) or self.headers.get('Sec-Fetch-Site') == 'cross-site':
            self.error(403, 'Cross-origin request denied')
            return False
        supplied = self.headers.get('X-COREADX-Token','')
        if (mutation or protected) and not (supplied.isascii() and hmac.compare_digest(supplied, self.server.token)):
            self.error(403, 'Session token required; reload Studio')
            return False
        return True

    def do_GET(self):
        path = urlsplit(self.path).path
        protected = path.startswith('/api/') and path not in ('/api/health','/api/runtimes','/api/agents','/api/security')
        if not self.allowed(protected=protected):
            return
        try:
            if path in ('/', '/app.js', '/style.css'):
                filename, mime = {'/':('index.html','text/html; charset=utf-8'),'/app.js':('app.js','text/javascript; charset=utf-8'),'/style.css':('style.css','text/css; charset=utf-8')}[path]
                data = (ROOT / 'studio' / 'alpha' / filename).read_bytes()
                if path == '/':
                    data = data.replace(b'__SESSION_TOKEN__', self.server.token.encode('ascii'))
                self.send_data(200,data,mime)
            elif path == '/api/health':
                self.send_data(200,{'status':'ok','version':'0.3.0','product_version':release.VERSION,'active':self.server.engine.active is not None or self.server.engine.repo_busy,
                                    'legacy_blocked':legacy_active(),'knowledge_version':'0.5.0','workflow_version':'0.6.0','monitor_version':monitor.VERSION,'runtime':'COREADX','runtime_version':provider.VERSION,'security_version':security.VERSION,'stability_version':STABILITY_VERSION,'collaboration_version':collaboration.VERSION,'workspace_version':workspace_v12.VERSION,'git_version':git_review_v13.VERSION,'testing_version':testing_v14.VERSION,'memory_version':memory_v15.VERSION,'delegation_version':delegation_v16.VERSION,'repair_version':repair_v17.VERSION,'pipeline_version':pipeline_v18.VERSION,'operations_version':operations_v19.VERSION,'test_cleanup_pending':self.server.engine.test_cleanup_pending(),'security_valid':security.status()['valid'],'mode':'text-only pilot (Hermes: prompt policy, not sandbox)'})
            elif path == '/api/operations':
                self.send_data(200,operations_v19.report(self.server.engine.db.path,ROOT,legacy_blocked=legacy_active(),core_active=self.server.engine.active is not None or self.server.engine.repo_busy,probe_docker=True))
            elif path == '/api/security':
                self.send_data(200,security.status())
            elif path == '/api/runtimes':
                permitted=security.status()['effective_providers']
                options=provider.configured_options()
                for option in options:
                    option['policy_allowed']=option['provider'] in permitted
                    option['ready']=option['ready'] and option['policy_allowed']
                self.send_data(200,{'version':provider.VERSION,'options':options})
            elif path == '/api/monitor':
                self.send_data(200,monitor.summary(self.server.engine.db))
            elif path == '/api/agents':
                registry = json.loads((ROOT/'agents'/'registry.json').read_text(encoding='utf-8-sig'))
                self.send_data(200,[{k:a.get(k) for k in ('id','name','role','runtime_profile')} for a in registry if a.get('id') in AGENT_IDS])
            elif path == '/api/knowledge':
                query = parse_qs(urlsplit(self.path).query).get('q',[''])[0]
                self.send_data(200,self.server.engine.db.search_knowledge(query))
            elif path == '/api/jobs':
                self.send_data(200,self.server.engine.db.list())
            elif path == '/api/legacy/jobs':
                self.send_data(200,legacy_jobs())
            elif re.fullmatch('/api/jobs/'+JOB_ID+'/pipeline',path):
                with self.server.engine.db.connect() as conn:
                    conn.execute('BEGIN')
                    self.send_data(200,pipeline_v18.inspect(conn,path.split('/')[3]))
            elif re.fullmatch('/api/jobs/'+JOB_ID+'/repairs(?:/'+JOB_ID+')?',path):
                parts=path.split('/')
                with self.server.engine.db.connect() as conn:
                    if len(parts)==6:
                        self.send_data(200,repair_v17.detail(conn,parts[3],parts[5]))
                    else:
                        workspace_v12.require_job(conn,parts[3])
                        self.send_data(200,[dict(r) for r in conn.execute('SELECT id,path,status,run_id,created_at FROM repairs_v17 WHERE job_id=? ORDER BY created_at DESC',(parts[3],))])
            elif re.fullmatch('/api/jobs/'+JOB_ID+'/tests',path):
                with self.server.engine.db.connect() as conn:
                    self.send_data(200,testing_v14.history(conn,path.split('/')[3]))
            elif re.fullmatch('/api/jobs/'+JOB_ID+'/tests/'+JOB_ID,path):
                parts=path.split('/')
                with self.server.engine.db.connect() as conn:
                    self.send_data(200,testing_v14.detail(conn,parts[3],parts[5]))
            elif re.fullmatch('/api/jobs/'+JOB_ID+'/git',path):
                with self.server.engine.db.connect() as conn:
                    conn.execute('BEGIN')
                    self.send_data(200,git_review_v13.review(conn,ROOT,path.split('/')[3]))
            elif re.fullmatch('/api/jobs/'+JOB_ID+'/workspace',path):
                args=parse_qs(urlsplit(self.path).query)
                with self.server.engine.db.connect() as conn:
                    conn.execute('BEGIN')
                    job_id=path.split('/')[3]
                    if 'path' in args:
                        rev=int(args['revision'][0]) if 'revision' in args else None
                        self.send_data(200,workspace_v12.read(conn,job_id,args['path'][0],rev))
                    else:
                        self.send_data(200,workspace_v12.list_files(conn,job_id))
            elif re.fullmatch('/api/jobs/'+JOB_ID+'/collaboration',path):
                self.send_data(200, collaboration.view(self.server.engine.db.get(path.split('/')[3])))
            elif re.fullmatch('/api/jobs/'+JOB_ID,path):
                self.send_data(200,self.server.engine.db.get(path.rsplit('/',1)[1]))
            else:
                self.error(404,'Not found')
        except KeyError:
            self.error(404,'Job not found')
        except ValueError as exc:
            self.error(400,str(exc)[:500])
        except Exception:
            self.error(500,'Could not read data; check local server')

    def do_POST(self):
        if not self.allowed(mutation=True):
            return
        path = urlsplit(self.path).path
        try:
            if self.headers.get_content_type() != 'application/json':
                self.error(415,'JSON required')
                return
            size = int(self.headers.get('Content-Length','0'))
            limit = 131072 if re.fullmatch('/api/jobs/'+JOB_ID+'/workspace',path) else 32768
            if not 0 < size <= limit:
                self.error(413,'Request size invalid')
                return
            data = json.loads(self.rfile.read(size))
            if not isinstance(data,dict):
                raise ValueError('JSON object required')
            if path == '/api/memory/preview':
                with self.server.engine.db.connect() as conn:
                    conn.execute('BEGIN')
                    self.send_data(200,memory_v15.preview(conn,data.get('query'),data.get('source_job')))
                return
            if path == '/api/knowledge':
                self.send_data(201,self.server.engine.db.add_knowledge(data))
                return
            pipe_match = re.fullmatch('/api/jobs/('+JOB_ID+')/pipeline/(review|commit|preview|publish|pr)',path)
            if pipe_match:
                self.send_data(200,self.server.engine.pipeline_action(pipe_match[1],pipe_match[2],data))
                return
            repair_match = re.fullmatch('/api/jobs/('+JOB_ID+')/repairs/(preview|generate|apply)',path)
            if repair_match:
                self.send_data(200,self.server.engine.repair_action(repair_match[1],repair_match[2],data))
                return
            test_match = re.fullmatch('/api/jobs/('+JOB_ID+')/tests/(preview|run)',path)
            if test_match:
                if test_match[2]=='preview':
                    self.send_data(200,self.server.engine.test_preview(test_match[1]))
                else:
                    run_id=self.server.engine.start_test(test_match[1],data)
                    self.send_data(202,{'id':run_id,'accepted':True})
                return
            clean_match = re.fullmatch('/api/jobs/('+JOB_ID+')/tests/('+JOB_ID+')/cleanup',path)
            if clean_match:
                if data.get('approved') is not True:
                    raise ValueError('Explicit container cleanup approval required')
                self.send_data(200,{'cleaned':self.server.engine.cleanup_test(clean_match[1],clean_match[2])})
                return
            git_match = re.fullmatch('/api/jobs/('+JOB_ID+')/git/(commit|preview|publish|pr)',path)
            if git_match:
                if data.get('approved') is not True:
                    raise ValueError('Explicit Git operation approval required')
                self.send_data(200,self.server.engine.repository_action(git_match[1],git_match[2],data))
                return
            ws_match = re.fullmatch('/api/jobs/('+JOB_ID+')/workspace(?:/(export))?',path)
            if ws_match:
                if data.get('approved') is not True:
                    raise ValueError('Explicit workspace approval required')
                method=self.server.engine.export_workspace if ws_match[2] else self.server.engine.save_workspace
                self.send_data(201,method(ws_match[1],data))
                return
            note_match = re.fullmatch('/api/jobs/('+JOB_ID+')/collaboration',path)
            if note_match:
                self.send_data(201,self.server.engine.add_collaboration_note(note_match[1],data.get('recipient'),data.get('body')))
                return
            if path == '/api/jobs':
                request = data.get('request')
                if not isinstance(request,str) or not 1 <= len(request.strip()) <= 4000:
                    raise ValueError('Project request must contain 1-4000 characters')
                ids = data.get('knowledge_ids', [])
                if not isinstance(ids,list):
                    raise ValueError('Knowledge IDs must be a list')
                if ids and data.get('knowledge_approved') is not True:
                    raise ValueError('Explicit approval required to share selected knowledge')
                mode = data.get('mode','standard')
                if mode not in ('standard','engineering','delegation'):
                    raise ValueError('Invalid workflow mode')
                binding = provider.normalize(data.get('runtime',provider.HERMES))
                if binding['provider']!='hermes' and data.get('runtime_approved') is not True:
                    raise ValueError('Explicit direct runtime approval required')
                if binding['provider']=='hermes' and mode in ('standard','delegation') and data.get('hermes_risk_ack') is not True:
                    raise ValueError('Hermes compatibility risk must be explicitly acknowledged')
                job_id = self.server.engine.start('create',request.strip(),ids,mode=mode,binding=binding,memory_approval=data.get('memory_approval'))
            else:
                match = re.fullmatch('/api/jobs/('+JOB_ID+')/(run|resume|retry-plan)',path)
                if not match:
                    self.error(404,'Not found')
                    return
                if data.get('approved') is not True:
                    raise ValueError('Explicit approval required')
                if match[2] in ('resume','retry-plan') and data.get('confirm_stopped') is not True:
                    raise ValueError('Confirm old requests have stopped before retrying')
                binding = self.server.engine.db.get(match[1])['runtime']
                if binding['provider']!='hermes' and (data.get('runtime_approved') is not True or data.get('runtime') != binding):
                    raise ValueError('Approve the exact project runtime; refresh Studio')
                if binding['provider']=='hermes' and data.get('hermes_risk_ack') is not True:
                    raise ValueError('Hermes compatibility risk must be explicitly acknowledged')
                job_id = self.server.engine.start(match[2],match[1],expected_stage=data.get('expected_stage'),expected_notes_revision=data.get('expected_notes_revision'),expected_plan_sha256=data.get('expected_plan_sha256'))
            self.send_data(202,{'id':job_id,'accepted':True})
        except KeyError:
            self.error(404,'Job not found')
        except (ValueError,TypeError) as exc:
            self.error(400,str(exc)[:500])
        except Exception:
            self.error(500,'Could not start job; check local server')

    def log_message(self, fmt, *args):
        # Do not log URL queries, credentials or arbitrary request headers.
        print('[API] request handled',flush=True)


def main():
    parser = argparse.ArgumentParser(description='COREADX Studio '+release.VERSION+' / Core API v0.3')
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--timeout',type=int,default=180)
    parser.add_argument('--no-browser',action='store_true')
    args = parser.parse_args()
    if not 1024 <= args.port <= 65535 or not 10 <= args.timeout <= 900:
        parser.error('Invalid port or timeout')
    with instance_lock():
        db = TaskManager()
        engine = Engine(db,timeout=args.timeout)
        with Server(('127.0.0.1',args.port),engine) as server:
            db.recover()
            print('COREADX Studio '+release.VERSION+' / Core API v0.3 / Operations v1.9',flush=True)
            print('Open '+server.origin,flush=True)
            print('Local only. Stop idle server with Ctrl+C. No agent calls at startup.',flush=True)
            if not args.no_browser:
                webbrowser.open(server.origin)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
            finally:
                engine.close()


if __name__ == '__main__':
    main()
