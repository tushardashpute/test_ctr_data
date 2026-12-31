"""Per-environment settings from an env file instead of hand-typed `export` lines.

    python -m ctr_a2a.orchestrator --env-file config/env/uat.env --batch-id ...
    streamlit run ctr_ui/app.py -- --env-file config/env/uat.env
    CTR_ENV_FILE=config/env/uat.env python ctr_source.py --extract data/extract

Rules:
- One file per environment (dev, uat, prod); real files are git-ignored, only *.env.example are committed.
- A variable that is already set in the real environment WINS over the file, so a secret manager, CI job or
  Kubernetes secret can override any value.
- Values are never printed. On macOS/Linux a file readable by group/others is refused (it holds passwords).
- Child processes (the six agents) inherit the loaded values, so the file only has to be given to the main job.
"""
from __future__ import annotations

import os
import stat
import sys
from pathlib import Path

LOADED: dict[str, str] = {}


def parse(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for number, raw in enumerate(text.splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            raise ValueError(f"line {number}: expected KEY=VALUE")
        key, value = line.split("=", 1)
        key, value = key.strip(), value.strip()
        if not key.replace("_", "").isalnum() or key[0].isdigit():
            raise ValueError(f"line {number}: invalid variable name {key!r}")
        if value[:1] in {'"', "'"} and value.endswith(value[:1]) and len(value) >= 2:
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        values[key] = value
    return values


def load_env_file(path: str | Path) -> list[str]:
    """Load the file into os.environ without overriding existing variables. Returns the names that were set."""
    file = Path(path).expanduser()
    if not file.is_file():
        raise FileNotFoundError(f"env file not found: {file}")
    if os.name == "posix" and file.stat().st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise PermissionError(f"{file} is readable by other users; run: chmod 600 {file}")
    try:
        values = parse(file.read_text(encoding="utf-8"))
    except ValueError as error:
        raise ValueError(f"{file}: {error}") from None
    applied = []
    for key, value in values.items():
        if key not in os.environ:
            os.environ[key] = value
            LOADED[key] = str(file)
            applied.append(key)
    return applied


def bootstrap(argv: list[str] | None = None) -> str | None:
    """Honour `--env-file PATH` (removed from argv) or CTR_ENV_FILE. Called when ctr_db is first imported."""
    argv = sys.argv if argv is None else argv
    path = None
    for index, arg in enumerate(list(argv)):
        if arg == "--env-file" and index + 1 < len(argv):
            path = argv[index + 1]
            del argv[index:index + 2]
            break
        if arg.startswith("--env-file="):
            path = arg.split("=", 1)[1]
            del argv[index]
            break
    path = path or os.environ.get("CTR_ENV_FILE")
    if path:
        load_env_file(path)
    return path
