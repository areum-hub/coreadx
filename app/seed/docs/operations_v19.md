# COREADX v1.9 — Production Readiness & Optimization

This feature is included in the integrated 2.0 RC1 source snapshot. See the repository README for an isolated local demonstration.

## Operations

Use Operations > Run local checks. This performs explicit read-only database integrity and foreign key checks, agent-registry and policy checks, configuration and CLI detection, and local Docker daemon/image metadata checks. It does not send prompts, authenticate to GitHub, pull images, execute project files, or test the actual isolation. A missing Docker CLI in the Core PATH is reported separately. Restart the Core after installing Docker Desktop or updating PATH.

CLI (in the project directory, standard Python):

```
python -m core.operations_v19 diagnose --probe-docker
```

For an embedded Python-only installation, run this PowerShell command in the project directory:

```powershell
$root = "$HOME\Projects\COREADX"
Set-Location -LiteralPath $root
& "$root\.runtime\python-3.14.11\python.exe" -B -c 'import sys,runpy;sys.path.insert(0,sys.argv.pop(1));runpy.run_module("core.operations_v19",run_name="__main__")' $root diagnose --probe-docker
```

## Maintenance

Confirm no old CLI/agent processes are active. Close Studio and the Core server (Ctrl+C only in its own idle console, if present). Offline maintenance obtains the existing Core instance lock, refuses running or unresolved records, and creates a separately verified SQLite backup. Use only one operation at a time. `optimize` also installs missing query indexes and runs `PRAGMA optimize`. No automatic VACUUM or data deletion.

```
python -m core.operations_v19 backup
python -m core.operations_v19 optimize
```

Use the embedded Python command above with `backup` or `optimize` in place of `diagnose --probe-docker` if required. Backups contain project data and should be protected. They do not include exports, Git repositories, Hermes profiles, API credentials, or the desktop installer. Rehearse restore to a separate directory and verify before replacing a live database; never overwrite while Core is running.

## Release controls

The Git & Review screen still supports local reviews and commits. Core API calls to its publish/PR endpoints now reject publication. Use Pipeline to approve the exact current passing test, review and certify the commit, and separately approve branch publication and Draft PR. Old publication records remain readable. This does not control Git or Hermes tools executed independently of Core, and does not disable previously created remote CI workflows.

## Optimization

Five indexes support recent jobs, task order, active calls, repair history, and pending test cleanup. Studio avoids reconstructing an unchanged project list, avoids fetching hidden project details, and skips interval refreshes while its document is hidden. Visibility changes trigger a refresh. No model-latency or throughput gain is claimed without real measurements.

## Required manual validation before v2.0

- Launch installed EXE and confirm Core 1.9 operations health/version; run local diagnostics.
- Complete a real model call for each intended runtime and exercise a failed/interrupted-stage resume.
- Install Docker Desktop, confirm Linux daemon and local image, run a benign known-result test, and inspect container isolation/cleanup.
- Exercise failed test -> approved repair -> passing retest -> local verified release.
- Publish only to a private test repository with explicit approval; verify Draft PR and any CI side effects.
- Rehearse a database backup restore to a separate copy; back up Git/export files separately.
- Inspect desktop GUI and compare responsiveness and memory on target Windows hardware. Rebuild and sign distributable for external release.

This patch is not a production certification or an OS-level sandbox for Hermes. No real model calls, Docker containers, external GitHub actions, or Windows EXE execution are performed by the automated local test suite.
