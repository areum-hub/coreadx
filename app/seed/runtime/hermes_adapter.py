import json
import os
import shutil
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]

def find_cli():
    cli = shutil.which("hermes")
    if cli: return cli
    p = Path(os.environ.get("LOCALAPPDATA", "")) / "hermes" / "bin" / "hermes.exe"
    return str(p) if p.is_file() else None

class HermesAdapter:
    def __init__(self):
        self.cli = find_cli()
        if not self.cli: raise RuntimeError("Hermes CLI is not installed or not in PATH")
        with (ROOT / "agents" / "registry.json").open(encoding="utf-8-sig") as file:
            self.agents = {a["id"]: a for a in json.load(file)}
