"""Verify the reference source in a disposable copy; never touch the live workspace."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
with tempfile.TemporaryDirectory(prefix="coreadx-verify-") as tmp:
    app = Path(tmp) / "app"
    shutil.copytree(ROOT / "app", app, ignore=shutil.ignore_patterns(
        "data", "logs", "backups", "workspace", "exports", "intelligence", ".runtime",
        "node_modules", "__pycache__", ".env*", "*.sqlite*", "*.db", "*.log", "*.jsonl"))
    env = {k: v for k, v in os.environ.items() if k.upper() not in {
        "COREADX_OPENAI_API_KEY", "COREADX_OPENAI_MODEL", "COREADX_OLLAMA_MODEL",
        "OPENAI_API_KEY", "GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "PYTHONPATH", "PYTHONHOME"}}
    subprocess.run([sys.executable, "-X", "utf8", "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
                   cwd=app / "seed", env=env, check=True)
    node = shutil.which("node")
    if not node:
        raise SystemExit("Node.js unavailable; Core tests completed, desktop tests not run.")
    subprocess.run([node, "--check", "seed/studio/alpha/app.js"], cwd=app, env=env, check=True)
    subprocess.run([node, "--test", "controller.test.cjs", "workspace.test.cjs"], cwd=app, env=env, check=True)
