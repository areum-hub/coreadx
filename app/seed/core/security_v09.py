"""Local Core policy. Not an OS sandbox, account authentication or DLP system."""
import json
import os
import re
from pathlib import Path

VERSION = '0.9.0'
ROOT = Path(__file__).resolve().parents[1]
POLICY_PATH = ROOT / 'config' / 'security_v09.json'
PROVIDERS = {'hermes', 'openai', 'ollama'}
KEYS = {'mode', 'paused', 'allowed_providers', 'max_calls_per_job', 'max_prompt_chars', 'max_output_chars'}
# High-confidence patterns, not a comprehensive secret detector.
SECRET_PATTERN = re.compile(r'-----BEGIN (?:[A-Z0-9]+ )?PRIVATE KEY-----|\bsk-(?:proj-|svcacct-|ant-)?[A-Za-z0-9_-]{20,}|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}')

class PolicyError(ValueError):
    pass


def load():
    try:
        if POLICY_PATH.stat().st_size > 16384:
            raise ValueError()
        p = json.loads(POLICY_PATH.read_text(encoding='utf-8-sig'))
        if not isinstance(p, dict) or set(p) != KEYS:
            raise ValueError()
        if p['mode'] not in ('compatibility', 'direct-text-only') or type(p['paused']) is not bool:
            raise ValueError()
        providers = p['allowed_providers']
        if not isinstance(providers, list) or not all(isinstance(x, str) and x in PROVIDERS for x in providers) or len(set(providers)) != len(providers):
            raise ValueError()
        for key, lo, hi in [('max_calls_per_job', 1, 100), ('max_prompt_chars', 1000, 150000), ('max_output_chars', 1000, 200000)]:
            if type(p[key]) is not int or not lo <= p[key] <= hi:
                raise ValueError()
        return p
    except (OSError, UnicodeError, ValueError, TypeError):
        raise PolicyError('Security policy missing or invalid; runtime calls blocked. Review config/security_v09.json.') from None


def allowed(p, provider):
    return not p['paused'] and provider in p['allowed_providers'] and not (p['mode'] == 'direct-text-only' and provider == 'hermes')


def require_provider(provider, p=None):
    p = load() if p is None else p
    if not allowed(p, provider):
        raise PolicyError('Runtime blocked by local security policy. No automatic fallback.')
    return p


def status():
    try:
        p = load()
    except PolicyError:
        return {'version': VERSION, 'valid': False, 'mode': 'blocked', 'paused': True, 'effective_providers': []}
    return {'version': VERSION, 'valid': True, **p, 'effective_providers': sorted(x for x in PROVIDERS if allowed(p,x))}


def scan(text):
    if not isinstance(text, str):
        raise PolicyError('Text input required')
    key = os.getenv('COREADX_OPENAI_API_KEY', '').strip()
    if SECRET_PATTERN.search(text) or (len(key) >= 8 and key in text):
        raise PolicyError('Possible credential detected; text rejected. Remove credentials before continuing.')


def check_prompt(text, p):
    scan(text)
    if not 1 <= len(text) <= p['max_prompt_chars']:
        raise PolicyError('Prompt exceeds local size policy')


def check_output(text, p):
    scan(text)
    if not 1 <= len(text) <= p['max_output_chars']:
        raise PolicyError('Runtime output exceeds local size policy')


def quota(conn, job_id, p):
    count = conn.execute('SELECT COUNT(*) FROM runtime_calls WHERE job_id=?', (job_id,)).fetchone()[0]
    if count >= p['max_calls_per_job']:
        raise PolicyError('Project runtime call limit reached. Review the project and local policy; no call was sent.')
    return count
