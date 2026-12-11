# COREADX Security v0.9.0

This upgrade protects the local v0.3 Core API / Studio workflow. It does not modify any Hermes profile or its memory. It does not apply to the legacy v0.1/v0.2 CLI, standalone Hermes, other local processes or gateway sessions.

## Policy

`config/security_v09.json` is a local owner-controlled JSON file. The default preserves compatibility with existing Hermes workflows, and Studio asks for acknowledgement before each Hermes execution action. Hermes retains its original tools and permissions and is not sandboxed. Do not send secrets or sensitive tasks to it. The `direct-text-only` mode blocks Hermes and only allows configured OpenAI and/or Ollama text adapters (no tools supplied by Core). Ollama locality still depends on the installed server/model. Direct OpenAI calls may incur API charges. No provider fallback.

Default: `mode=compatibility`, `paused=false`, `allowed_providers=[hermes,openai,ollama]`, `max_calls_per_job=12`, `max_prompt_chars=150000`, `max_output_chars=200000`.

Edit the file locally, ideally while idle, then refresh Security and runtime options. The policy is re-read at new execution boundaries. To stop new calls set `paused=true`; this does not stop a currently running call. Missing or invalid policy blocks new calls. Recorded runtime attempts (including unsuccessful/interrupted attempts) count toward the per-project call ceiling, including v0.7/v0.8 records; not an API spending limit, and Hermes may make multiple internal requests. A call admitted immediately before a policy change may continue. Keep legacy CLI closed to avoid bypassing this policy.

The secret guard recognizes certain high-confidence key formats and the exact configured COREADX OpenAI API key (length >= 8). It checks new project/knowledge text and complete prompts before dispatch, and checks returned text before storing it. It cannot recognize all secrets, remove historical data, or prevent a provider from generating/logging sensitive material. The database and backups are not encrypted. Do not store confidential material or API keys in project text. Windows command-line length constraints still apply to the existing Hermes adapter.

## API

`GET /api/health` and `GET /api/security` remain available without a session header, along with public local runtime/agent status. Project, knowledge, monitor, and legacy-history reads now require the same Studio session token as mutations. Requests from foreign browser origins are rejected. This is browser request protection, not local account authentication: any local process can retrieve Studio HTML and its session token. Keep binding on loopback only. Never expose the port over a network. Existing external clients need to be updated.

## Install and backup

The public snapshot excludes legacy installers and live workspace upgrades. See the root README for a separate demo copy.

## Validate

```powershell
Invoke-RestMethod 'http://127.0.0.1:8765/api/health'
Invoke-RestMethod 'http://127.0.0.1:8765/api/security'
# From the isolated demo workspace directory
python -m unittest discover -s tests -p test_security_v09.py -v
```

Tests expect the original default policy. Tests use temporary databases and fake agents; no real model requests. Windows PowerShell, Electron rendering and real Hermes execution require local verification.
