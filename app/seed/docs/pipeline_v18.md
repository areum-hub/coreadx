# COREADX v1.8 — Engineering Pipeline Automation

This feature is included in the integrated 2.0 RC1 source snapshot. See the repository README for an isolated local demonstration.

## Pipeline

Choose a project in Pipeline. Open the project and finish its Standard, Engineering, or Autonomous Delegation workflow. Open Workspace and review/save source files and Python unittest tests (`tests/test*.py`). The Pipeline derives the next action from persisted project, file, test and repair records. It updates every 2.5 seconds. It does not generate or extract files without user review. Review the exact snapshot and trusted local Docker image, then approve testing. The test engine is the existing v1.4 restricted Docker runner. If a failed test still matches current files and cleanup is verified, select a non-test Python source and preview the exact repair prompt. Approve Ethan's model call, review the diff/full replacement and approve a new file revision. Retest the new snapshot by a separate approval. If Docker is not ready, no tests or release approvals can proceed. Use Testing to resolve outstanding container cleanup.

## Release gate

The Pipeline requires a completed project, latest passing unittest record with exit code zero for the exact current Workspace manifest, and no unresolved container cleanup. A new file revision or a newer failed test invalidates earlier test evidence. Review the full Git snapshot and diff, enter a human review note and commit title, then approve a local commit or certify an already matching local commit. A release record binds job ID, local commit SHA, file snapshot SHA-256, test ID and review ID. If a newer test passes on identical files, explicitly review and record its evidence again. GitHub metadata preview, new branch publication and draft PR require the exact current recorded release and separate approval. The legacy Git & Review menu is unchanged and is NOT subject to this additional pipeline release gate. No merge, deployment, remote branch overwrite or arbitrary commands are performed. A test pass is not proof of correctness, test adequacy or safety.

## Verification and limits

`python -m unittest discover -s tests -p test_pipeline_v18.py -v`

`/api/health` reports `pipeline_version: 1.8.0`. Other pipeline API routes require the existing Studio session token. Local Git and SQLite tests use real implementations. Docker, model responses and GitHub API are mocked in the relevant tests. The actual Windows installation, Electron GUI, model calls and Docker execution require local validation. Headless Chromium could not open the loopback server because of an environment policy; JavaScript syntax and HTML ID checks passed. No external model calls or GitHub publication are performed by installation. This is an approval-driven pipeline, not fully unattended autonomous software engineering; no automatic repair loop, auto-merge, deployment, or OS-level isolation of Hermes is added. Existing repair and test quotas still apply.
