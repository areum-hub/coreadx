# COREADX v1.4 — Automated Testing & Secure Execution

This feature is included in the integrated 2.0 RC1 source snapshot. See the repository README for an isolated local demonstration.

## Local test prerequisite (Windows)

Install Docker Desktop from https://docs.docker.com/desktop/setup/install/windows-install/ and start it in **Linux containers** mode. Use a trusted official Python image. In your own PowerShell session, explicitly download the image once:

```powershell
docker version
docker info --format '{{.OSType}}'
docker pull python:3.14-slim
docker image inspect python:3.14-slim --format '{{.Id}}'
```

The OS type must be `linux`. Docker is optional for ordinary COREADX features. The test runner checks only the local daemon (`npipe:////./pipe/docker_engine` on Windows; local Unix socket on Linux), with a temporary CLI config. It does not use a remote context or pull images. If Docker or the image is not available, the execution is blocked; there is no Windows host fallback. The image ID shown in the approval is rechecked on execution. A tag alone is not proof that an image is trustworthy. Keep Docker Desktop, the VM and the image updated. The test runner has been tested with a simulated Docker daemon, not a real daemon on Windows.

## Studio: Testing

1. Create/select a project, save Python source and `tests/test*.py` files in Workspace, reviewing the contents before saving.
2. Open Testing, select that project and choose **Review test snapshot & local image**. Expand every file to review its content, revision, digest, and the image ID. Only saved Workspace files are used, not arbitrary folders or editor drafts.
3. Select **Approve & run isolated unittest** and confirm. A single test run is allowed at a time. The approved image and snapshot must match the current versions. The runner performs fixed `unittest` discovery inside the container; it does not accept shell commands, dependency installers or custom Docker flags.
4. Select a recorded run to inspect its state, manifest, exit status, output and cleanup status. Output is capped and screened for some common credential patterns. The output and code are untrusted; never treat a passing exit code as sufficient proof of correctness.
5. Use **Copy short QA note** to copy a limited result excerpt. Review it before manually adding it to a Founder collaboration note (next stage) or a separate repair project for Daniel/Ethan. The runner does not send results to models or change files automatically. The user reviews and saves corrected files, then approves a new test run.

## First smoke test (known benign code)

Save these two files in one project's Workspace, then review and run. No model calls are required if you create a local engineering-mode plan and manually save the files.

`src/mathutil.py`

```python
def add(a, b):
    return a + b
```

`tests/test_mathutil.py`

```python
import unittest
from src.mathutil import add

class TestAdd(unittest.TestCase):
    def test_add(self):
        self.assertEqual(add(2, 3), 5)
```

Expect `Ran 1 test` and `OK`, status `passed`, exit 0 and no cleanup pending. To verify failure reporting, change the assertion to `6`, save the revision and approve a new snapshot. Restore the correct assertion after testing. Do not test arbitrary untrusted code on your production machine.

## Security boundary and limits

Only reviewed text snapshots enter the container through standard input. Docker is configured for Linux network `none`, non-root UID/GID 65534, dropped capabilities, no-new-privileges, read-only root filesystem, no host mounts or Docker socket, a 32 MiB writable /tmp tmpfs, 256 MiB memory (no additional swap), 1 CPU and 64 PIDs. The runner inspects the created container before starting it. It limits the attach phase to 120 seconds and drains output into a bounded buffer. Docker CLI setup/cleanup also has time limits. Test output is not written to the model, GitHub or external services automatically. The Docker image itself must be trusted; this is defense in depth, not a guarantee of sandbox security against malicious code or engine/VM/kernel vulnerabilities. No network or dependency installation; only Python standard-library unittest initially. Test code can falsify its own result or exhaust resources. Other existing Hermes execution paths remain subject to their own policies and are not isolated by v1.4.

A test whose Core server crashes is marked interrupted; a run with unconfirmed cleanup blocks new tests. Once the previous execution has ended, use the Testing screen's explicit cleanup action to remove only the precisely named and labeled container belonging to that recorded run. No unrelated containers or images are deleted. If the local daemon is unavailable, restore its connection before retrying cleanup. Do not delete SQLite records or bypass the cleanup state. The existing jobs, agent stage approvals, and previous run history are preserved.

## Verification

```powershell
Invoke-RestMethod 'http://127.0.0.1:8765/api/health' | Format-List
# From the isolated demo workspace directory
python -m unittest discover -s tests -p test_testing_v14.py -v
```

Expected `testing_version : 1.4.0`, `test_cleanup_pending : False` (when no test is running and no orphan needs cleanup). Automated tests simulate the Docker API/CLI, verify authorization, manifest staleness, local project isolation, output caps, process timeout and recovery; known benign Python fixtures also verify the fixed bootstrap. Actual Docker enforcement, Windows installation and desktop rendering require user-PC testing.
