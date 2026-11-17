"""Load YAML defaults and flag registry."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

import yaml

from af3_tui.paths import config_dir


def load_yaml(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in {path}")
    return data


def user_settings_path() -> Path:
    return Path.home() / ".config" / "af3_tui" / "settings.yaml"


@lru_cache(maxsize=1)
def load_defaults() -> Dict[str, Any]:
    defaults = load_yaml(config_dir() / "defaults.yaml")
    settings_path = user_settings_path()
    if settings_path.is_file():
        settings = load_yaml(settings_path)
        if "jobs_root" in settings:
            defaults["jobs_root"] = settings["jobs_root"]
    return defaults


def save_jobs_root(jobs_root: Optional[str]) -> None:
    settings_path = user_settings_path()
    settings = load_yaml(settings_path) if settings_path.is_file() else {}
    if jobs_root:
        settings["jobs_root"] = jobs_root
    else:
        settings.pop("jobs_root", None)
    settings_path.parent.mkdir(parents=True, exist_ok=True)
    with settings_path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(settings, f, sort_keys=True)
    reload_config()


@lru_cache(maxsize=1)
def load_flag_defs() -> Dict[str, Any]:
    return load_yaml(config_dir() / "run_alphafold_flags.yaml")


def reload_config() -> None:
    load_defaults.cache_clear()
    load_flag_defs.cache_clear()
