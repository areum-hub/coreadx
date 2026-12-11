"""RC2 runtime: independent console group, structured local diagnostics.
No raw stderr, command line, prompts or environment values are written to logs.
"""
import asyncio
import json
import logging
from logging.handlers import RotatingFileHandler
import os
import re
import subprocess
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from runtime.hermes_adapter import HermesAdapter, ROOT

VERSION = '1.0.0-rc.2'
CONTROL_C_EXIT = 0xC000013A


class HermesInterrupted(RuntimeError):
    """The requested process exited with an interruption status, not a model failure."""


def is_control_exit(code):
    return isinstance(code, int) and (code & 0xffffffff) == CONTROL_C_EXIT


def process_options(windows):
    if windows:
        # Numeric fallbacks keep the flag contract testable on non-Windows hosts.
        return {'creationflags': getattr(subprocess, 'CREATE_NEW_PROCESS_GROUP', 0x200) |
                getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)}
    return {'start_new_session': True}


def stderr_category(raw):
    # Retain only fixed, non-secret classifications, never arbitrary stderr text.
    text = raw.decode('utf-8', errors='replace') if isinstance(raw, bytes) else str(raw or '')
    text = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', text).lower()
    for pattern, kind in (
        (r'\b429\b|rate.limit|too many requests|quota exceeded', 'Rate limit or quota'),
        (r'\b401\b|unauthorized|invalid api key|authentication failed', 'Authentication'),
        (r'\b403\b|permission denied|access denied|forbidden', 'Permission denied'),
        (r'timed?\s*out|timeout|deadline exceeded', 'Timeout'),
        (r'connection refused|connection reset|network unreachable|dns|certificate verify|ssl error', 'Network or TLS'),
        (r'unknown (option|argument)|unrecognized arguments|no such option', 'CLI arguments'),
        (r'profile.*(not found|missing|does not exist)', 'Profile configuration'),
        (r'model.*(not found|unavailable|not supported)', 'Model unavailable'),
        (r'keyboardinterrupt|control.c|0xc000013a', 'Console interruption'),
    ):
        if re.search(pattern, text):
            return kind
    return 'Unclassified stderr' if text.strip() else 'No stderr'


def log_event(entry):
    """Rotate local structured diagnostics; logging failure never masks the original error."""
    try:
        folder = ROOT / 'logs'
        folder.mkdir(parents=True, exist_ok=True)
        logger = logging.getLogger('coreadx.hermes.rc2')
        logger.setLevel(logging.INFO)
        logger.propagate = False
        target = str(folder / 'hermes_runtime_rc2.jsonl')
        # Server dispatch is serial; use a per-event handler to avoid stale file handles.
        handler = RotatingFileHandler(target, maxBytes=1024*1024, backupCount=3, encoding='utf-8')
        try:
            logger.addHandler(handler)
            logger.info(json.dumps({'time': datetime.now(timezone.utc).isoformat(), **entry}, ensure_ascii=True))
        finally:
            logger.removeHandler(handler)
            handler.close()
    except Exception:
        print('[Hermes RC2] Diagnostic log unavailable.', flush=True)


async def stop_request(proc, io):
    # Never stop a gateway or kill a process by its executable name.
    if proc.returncode is None:
        if os.name == 'nt':
            try:
                system = Path(os.environ.get('SystemRoot', r'C:\Windows')) / 'System32' / 'taskkill.exe'
                killer = await asyncio.create_subprocess_exec(
                    str(system), '/PID', str(proc.pid), '/T', '/F',
                    stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
                    **process_options(True))
                try:
                    await asyncio.wait_for(killer.wait(), timeout=5)
                except TimeoutError:
                    if killer.returncode is None:
                        killer.kill()
                    await killer.wait()
            except (OSError, TimeoutError, ProcessLookupError):
                pass
        else:
            # Session created solely for this request.
            import signal
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                pass
        if proc.returncode is None:
            try:
                proc.kill()
            except ProcessLookupError:
                pass
    try:
        await asyncio.wait_for(asyncio.shield(io), timeout=5)
    except (Exception, asyncio.CancelledError):
        io.cancel()
        await asyncio.gather(io, return_exceptions=True)
    return proc.returncode is not None


class AsyncHermesAdapter(HermesAdapter):
    async def execute(self, agent_id, prompt, timeout=180):
        profile = self.agents[agent_id].get('runtime_profile')
        if not profile:
            raise RuntimeError(f'Profile missing: {agent_id}')
        command = [self.cli, '--profile', profile, 'chat', '--quiet', '--query', prompt]
        start = time.monotonic()
        diagnostic = uuid.uuid4().hex[:12]
        pid = None
        stderr = b''
        code = None
        def record(status, category=None, stopped=None):
            log_event({'diagnostic_id': diagnostic, 'agent': agent_id, 'pid': pid,
                       'status': status, 'exit_code': code,
                       'exit_hex': f'0x{code & 0xffffffff:08X}' if isinstance(code, int) else None,
                       'stderr_bytes': len(stderr), 'stderr_category': stderr_category(stderr),
                       'category': category, 'process_exit_observed': stopped,
                       'elapsed_ms': round((time.monotonic()-start)*1000)})
        try:
            proc = await asyncio.create_subprocess_exec(
                *command, cwd=ROOT, stdin=asyncio.subprocess.DEVNULL,
                env={k:v for k,v in os.environ.items() if k.upper() != 'COREADX_OPENAI_API_KEY'},
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                **process_options(os.name == 'nt'))
        except OSError as exc:
            record('failed', 'Process launch error')
            raise RuntimeError(f'{agent_id}: Hermes launch failed (OS error {exc.winerror if getattr(exc,"winerror",None) is not None else exc.errno}); diagnostic {diagnostic}') from None
        pid = proc.pid
        io = asyncio.create_task(proc.communicate())
        print(f'[{agent_id}] started (PID {pid}, diagnostic {diagnostic})', flush=True)
        try:
            while not io.done():
                left = timeout - (time.monotonic() - start)
                if left <= 0:
                    raise TimeoutError()
                done, _ = await asyncio.wait({io}, timeout=min(10,left))
                if not done:
                    print(f'[{agent_id}] waiting for response: {int(time.monotonic()-start)}s', flush=True)
            stdout, stderr = io.result()
            code = proc.returncode
        except (Exception, asyncio.CancelledError) as exc:
            stopped = await stop_request(proc, io)
            code = proc.returncode
            if io.done() and not io.cancelled():
                try:
                    _, stderr = io.result()
                except Exception:
                    pass
            hint = 'Verify earlier requests have stopped before retrying.'
            if not stopped:
                hint = 'Process exit not confirmed; do not retry until it is stopped.'
            if isinstance(exc, asyncio.CancelledError):
                record('interrupted','Request cancelled',stopped)
                raise HermesInterrupted(f'{agent_id}: request cancelled; {hint} Diagnostic {diagnostic}') from None
            if isinstance(exc, TimeoutError):
                record('failed','Timeout',stopped)
                raise TimeoutError(f'{agent_id}: exceeded {timeout}s; {hint} Diagnostic {diagnostic}') from None
            record('failed','Subprocess communication error',stopped)
            raise RuntimeError(f'{agent_id}: Hermes communication failed; {hint} Diagnostic {diagnostic}') from None
        if is_control_exit(code):
            record('interrupted','STATUS_CONTROL_C_EXIT',True)
            raise HermesInterrupted(f'{agent_id}: Windows control exit (0xC000013A); verify earlier requests stopped before retrying. Diagnostic {diagnostic}')
        if code != 0:
            kind = stderr_category(stderr)
            record('failed',kind,True)
            raise RuntimeError(f'{agent_id}: Hermes exited with code {code} (0x{code & 0xffffffff:08X}); stderr: {kind}. Diagnostic {diagnostic}')
        text = stdout.decode('utf-8', errors='replace').strip()
        if not text:
            record('failed','Empty response',True)
            raise RuntimeError(f'{agent_id}: empty response; stderr: {stderr_category(stderr)}. Diagnostic {diagnostic}')
        record('succeeded',stopped=True)
        print(f'[{agent_id}] response received ({time.monotonic()-start:.1f}s)', flush=True)
        return text
