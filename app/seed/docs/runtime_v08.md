# COREADX Runtime v0.8

The v0.8 upgrade keeps the existing Core API version (0.3.0), SQLite, Hermes profiles, workflow and knowledge data. Runtime selection is per project and stored in `job_runtime`; pre-v0.8 projects default to Hermes. Direct model IDs are fixed for each project. Hermes models remain managed by the individual Hermes profiles. There is no automatic provider fallback or automatic retry. No calls occur during installation, startup or runtime-options discovery.

## Standard startup

Start the Core from a separate demo copy as described in the repository README. Hermes remains the default. The Projects screen contains a new Execution runtime selector. Direct API alternatives are disabled until configured.

## Optional providers (server process configuration)

Before launching a Core server, close Studio and all local Studio browser tabs, and stop the *idle* Core server. If an old Core still runs, launching another process does not change its environment. Do not stop an active Core. Never paste a key into the project request or shared knowledge.

### Ollama

Install Ollama separately, start its local service, and download a suitable local model yourself. `ollama list` lists installed models. Check that the model runs locally and that Ollama is not forwarding to cloud models. From PowerShell:

```powershell
# From the isolated demo workspace directory
ollama list
$env:COREADX_OLLAMA_MODEL = Read-Host 'Installed local Ollama model ID'
python -m core.api_server --no-browser
```

The adapter connects only to `127.0.0.1:11434/v1/chat/completions`, with no OpenAI key. No models are downloaded by COREADX. Cloud-tagged names are rejected, but COREADX cannot guarantee what a local service does with requests.

### OpenAI Responses API

Optional, billable, separate from a ChatGPT subscription. Specify a model available to your API project. Run the server from a separate PowerShell 7 session so the key does not need to be written into a file or passed as a command-line argument:

```powershell
# From the isolated demo workspace directory
$env:COREADX_OPENAI_MODEL = Read-Host 'OpenAI API model ID'
$key = Read-Host 'OpenAI API key' -AsSecureString
$env:COREADX_OPENAI_API_KEY = ConvertFrom-SecureString $key -AsPlainText
Remove-Variable key
try { python -m core.api_server --no-browser }
finally { Remove-Item Env:COREADX_OPENAI_API_KEY -ErrorAction SilentlyContinue }
```

Open the loopback Studio URL printed by the running Core. OpenAI receives the submitted project text and approved knowledge/previous outputs when applicable. The adapter uses `https://api.openai.com/v1/responses`, `store:false`, no tools, max output tokens 4096. `store:false` does not promise zero provider retention. Timeout is best effort and a remote request may continue after a local timeout; confirm before retrying. No automatic retries. No keys are stored by the runtime configuration, telemetry or SQLite. The Hermes subprocess environment excludes `COREADX_OPENAI_API_KEY`, but this is not OS-level isolation.

## Validation

```powershell
Invoke-RestMethod 'http://127.0.0.1:8765/api/health'
(Invoke-RestMethod 'http://127.0.0.1:8765/api/runtimes').options | Format-Table provider,model,ready
# From the isolated demo workspace directory
python -m unittest discover -s tests -p test_runtime_v08.py -v
```

`ready` means configured, not confirmed model access or connectivity. The tests use mocks and isolated temporary databases. Live calls require an explicit project creation/approval and configured provider. Direct runtimes use only text with COREADX role prompts; they do not load Hermes memory, Skills, MCP or tools. Hermes continues to use its existing prompt policy, not a security sandbox. Runtime monitoring is grouped by agent; individual recent records identify the provider and model binding.
