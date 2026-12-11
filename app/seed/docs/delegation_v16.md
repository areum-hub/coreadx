# COREADX v1.6 — Autonomous Task Delegation

This feature is included in the integrated 2.0 RC1 source snapshot. See the repository README for an isolated local demonstration.

## Workflow

Select **Autonomous delegation — dynamic plan & stage approvals** in New project. The request, explicitly approved references, and aggregate historical agent operational metrics are sent to the configured AI runtime for Adrian's planning call. These metrics are not quality scores. There is no automatic provider fallback.

Adrian proposes one to six unique specialist agents, each with a text task, priority 1–3 (1 highest) and direct predecessor IDs. The engine validates the schema, known specialist IDs, call budget, dependencies and cycles. A deterministic topological sort picks the highest-priority ready task, breaking ties by registry order. The plan is saved in SQLite and fingerprinted. A malformed plan fails rather than executing any specialist; retry planning requires approval.

Review the ordered plan, dependencies, references and selected runtime. Approve each stage. Approval checks the stored plan fingerprint, expected agent and collaboration note revision. Each approved specialist receives the request, approved knowledge and only its direct predecessors' completed output excerpts (up to 3,500 characters per predecessor), plus stage-specific notes. The final Adrian review receives all completed excerpts. The user may add clarification notes through Collaboration. Each stage is a separate call, so incomplete work can be resumed without repeating completed tasks. Confirm all previous processes have stopped before retrying.

## Boundaries

Planning is dynamic, but execution is deliberately sequential and individually approved. No parallel execution, automatic replanning of accepted plans, repeated specialist within one plan, actual code changes, test runs or deployment from this mode. The user may create a new project for a different plan. Runtime budget is checked before planning and before every call; retries also consume call count. Hermes compatibility mode may still execute tools; text instructions are not an OS sandbox. Direct text-only mode is available under the existing security policy. The selected runtime must be configured; API calls may cost money. Only use non-sensitive inputs. Docker is not required for delegation. v1.4 container tests remain separately gated.

## Health and tests

`GET http://127.0.0.1:8765/api/health` includes `delegation_version: 1.6.0`. From the project directory: `python -m unittest discover -s tests -p test_delegation_v16.py -v`. Tests use a fake runtime and temporary SQLite database; real Windows/Electron/Hermes integration must be verified locally.
