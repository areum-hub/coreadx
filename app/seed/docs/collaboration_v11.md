# COREADX Collaboration 1.1.0

This feature is included in the integrated 2.0 RC1 source snapshot. See the repository README for an isolated local demonstration.

## Use

1. Start Studio from the isolated demo workspace. Check `/api/health` for `collaboration_version: 1.1.0` and `stability_version: 1.0.0-rc.2`.
2. Create an Engineering workflow project (or choose an existing engineering project). Open Collaboration and select that project.
3. Review stage states, recorded outputs and recent activity. The handoff preview is an excerpt of a saved output, not evidence of delivery or a fabricated message. On approval, the next stage receives prior completed-stage excerpts (up to 3500 characters each).
4. Add a Founder note to the next stage, up to three notes of 1200 characters each. Notes are stored locally, append-only in the UI, and do not trigger model calls. They may be added during approval or before retry. They are directly included only in that recipient's approved stage; downstream output may contain their content.
5. Open Project details, read the notes, approve the displayed stage and runtime. Stale note revisions or stage changes cause rejection. Retry a stopped stage only after checking the previous process is no longer active.
6. The Collaboration tab updates about every 2.5 seconds. It is polling, not WebSocket or token streaming. All existing approval, runtime selection, quota and credential checks remain in force.

## Verification

From the workspace: `python -m unittest discover -s tests -p test_collaboration_v11.py -v`. These tests use temporary SQLite and fake runtimes, not live AI requests. The API reads and writes `/api/jobs/{id}/collaboration` using the existing local session token. No account-level authorization, OS sandbox, autonomous peer chat, concurrent specialist execution or file changes are introduced. Keep notes non-sensitive; secret detection is limited and local storage is not encrypted.
