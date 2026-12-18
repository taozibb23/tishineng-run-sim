from __future__ import annotations

import os
from pathlib import Path


def load_env(path: str | os.PathLike | None = None, override: bool = False) -> Path | None:
    """Load a simple KEY=VALUE .env file from the project root.

    Existing shell variables win unless override=True. The helper is
    intentionally small (no shell expansion) so the project keeps a single
    auditable configuration path without a new dependency.
    """
    root = Path(__file__).resolve().parent.parent
    env_path = Path(path) if path is not None else root / ".env"
    if not env_path.is_file():
        return None

    for raw in env_path.read_text(encoding="utf-8-sig").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].lstrip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or any(ch.isspace() for ch in key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
            value = value[1:-1]
        if not override and key in os.environ:
            continue
        os.environ[key] = value
    return env_path


# Importing this module is enough to make the project-root .env available.
load_env()
