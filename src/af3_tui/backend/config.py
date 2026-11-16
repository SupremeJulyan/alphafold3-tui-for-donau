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


@lru_cache(maxsize=1)
def load_defaults() -> Dict[str, Any]:
    return load_yaml(config_dir() / "defaults.yaml")


@lru_cache(maxsize=1)
def load_flag_defs() -> Dict[str, Any]:
    return load_yaml(config_dir() / "run_alphafold_flags.yaml")


def reload_config() -> None:
    load_defaults.cache_clear()
    load_flag_defs.cache_clear()
