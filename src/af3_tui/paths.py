"""Resolve project root and config paths."""

from __future__ import annotations

import os
from pathlib import Path


def project_root() -> Path:
    """Prefer AF3_TUI_ROOT, else walk up from this package to find config/."""
    env = os.environ.get("AF3_TUI_ROOT")
    if env:
        return Path(env).resolve()
    here = Path(__file__).resolve().parent
    for candidate in [here, *here.parents]:
        if (candidate / "config" / "app.yaml").is_file():
            return candidate
    # editable install: src/af3_tui -> repo root
    return here.parents[1]


def config_dir() -> Path:
    """Return per-user configuration, falling back to bundled defaults in dev."""
    user_config = Path.home() / ".af3_tui" / "config"
    if (user_config / "app.yaml").is_file():
        return user_config
    return project_root() / "config"


def templates_dir() -> Path:
    return project_root() / "templates"


def default_jobs_root() -> Path:
    return Path.home() / ".af3_tui" / "jobs"
