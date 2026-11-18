"""Load YAML defaults and flag registry."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Dict

import yaml

from af3_tui.paths import config_dir


def load_yaml(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in {path}")
    return data


def user_settings_path() -> Path:
    return Path.home() / ".af3_tui" / "settings.yaml"


@lru_cache(maxsize=1)
def load_defaults() -> Dict[str, Any]:
    defaults = load_yaml(config_dir() / "defaults.yaml")
    defaults.pop("jobs_root", None)
    settings_path = user_settings_path()
    if settings_path.is_file():
        settings = load_yaml(settings_path)
        for key in ("model_dir", "run_data_pipeline", "run_inference", "language"):
            if key in settings:
                defaults[key] = settings[key]
        for section in ("dsub", "flags"):
            values = settings.get(section)
            if isinstance(values, dict):
                values = dict(values)
                if section == "flags" and "template_mmcif_dir" in values:
                    values.setdefault("pdb_database_path", values["template_mmcif_dir"])
                    values.pop("template_mmcif_dir", None)
                defaults[section] = {**(defaults.get(section) or {}), **values}
    return defaults


def save_user_settings(updates: Dict[str, Any]) -> None:
    settings_path = user_settings_path()
    settings = load_yaml(settings_path) if settings_path.is_file() else {}
    settings.pop("jobs_root", None)
    for key, value in updates.items():
        if key == "model_dir" and not value:
            settings.pop(key, None)
        elif key == "dsub" and isinstance(value, dict):
            settings[key] = {**(settings.get(key) or {}), **value}
        else:
            settings[key] = value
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
