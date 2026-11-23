"""Load YAML defaults and flag registry."""

from __future__ import annotations

from functools import lru_cache
import hashlib
import os
from pathlib import Path
import shutil
from typing import Any, Dict

import yaml

from af3_tui.paths import config_dir, project_root


class _IndentedSafeDumper(yaml.SafeDumper):
    def increase_indent(self, flow: bool = False, indentless: bool = False) -> Any:
        return super().increase_indent(flow, False)


def _dump_flag_yaml(data: Dict[str, Any]) -> str:
    return yaml.dump(
        data,
        Dumper=_IndentedSafeDumper,
        sort_keys=False,
        allow_unicode=True,
        indent=2,
    )


_PATH_FLAG_TYPES = {
    "model_dir": "directory",
    "db_dir": "directory",
    "json_path": "file",
    "output_dir": "directory",
    "pdb_database_path": "directory",
    "jax_compilation_cache_dir": "directory",
}


def _validate_flag_paths(values: Dict[str, Any]) -> None:
    for name, path_type in _PATH_FLAG_TYPES.items():
        value = values.get(name)
        if value is None or value == "" or value == []:
            continue
        if name == "db_dir" and isinstance(value, str):
            paths = [item.strip() for item in value.split(",") if item.strip()]
        else:
            paths = value if isinstance(value, (list, tuple)) else [value]
        for raw_path in paths:
            if not isinstance(raw_path, str) or not raw_path.strip():
                raise ValueError("{} contains an empty or invalid path".format(name))
            path = Path(raw_path).expanduser()
            valid = path.is_file() if path_type == "file" else path.is_dir()
            if not valid:
                expected = "an existing file" if path_type == "file" else "an existing directory"
                raise ValueError(
                    "{} must point to {}: {}".format(name, expected, raw_path)
                )


def load_yaml(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in {path}")
    return data


def user_settings_path() -> Path:
    return Path.home() / ".af3_tui" / "config" / "settings.yaml"


def user_job_settings_path() -> Path:
    return Path.home() / ".af3_tui" / "config" / "job.yaml"


def user_flag_registry_path() -> Path:
    return Path.home() / ".af3_tui" / "config" / "run_alphafold_flags.yaml"


def sync_system_config_once() -> bool:
    """Refresh bundled config snapshots once per system-config version."""
    source_dir = config_dir()
    names = ("app.yaml", "job.yaml", "run_alphafold_flags.yaml", "ccd_codes.yaml", "modifications.yaml")
    target_dir = Path.home() / ".af3_tui" / "config"
    marker = target_dir / ".system-config-version"
    try:
        digest = hashlib.sha256()
        for name in names:
            digest.update(name.encode("utf-8"))
            digest.update((source_dir / name).read_bytes())
        version = digest.hexdigest()
        if marker.is_file() and marker.read_text(encoding="utf-8").strip() == version:
            return False
        target_dir.mkdir(parents=True, exist_ok=True)
        user_settings_path().parent.mkdir(parents=True, exist_ok=True)
        # Migrate user-editable values from pre-separation installs once.
        if not user_settings_path().is_file() and (target_dir / "settings.yaml").is_file():
            legacy = load_yaml(target_dir / "settings.yaml")
            if "language" in legacy:
                user_settings_path().write_text(yaml.safe_dump({"language": legacy["language"]}, sort_keys=False), encoding="utf-8")
        if not user_job_settings_path().is_file() and (target_dir / "job.yaml").is_file():
            legacy = load_yaml(target_dir / "job.yaml")
            dsub = legacy.get("dsub") or {}
            editable = {key: dsub[key] for key in ("name", "queue", "nprocs", "nnodes") if key in dsub}
            if editable:
                user_job_settings_path().write_text(yaml.safe_dump({"dsub": editable}, sort_keys=False), encoding="utf-8")
        if not user_flag_registry_path().is_file() and (target_dir / "run_alphafold_flags.yaml").is_file():
            legacy = load_yaml(target_dir / "run_alphafold_flags.yaml")
            bundled = load_yaml(source_dir / "run_alphafold_flags.yaml")
            bundled_defaults = {item.get("name"): item.get("default") for item in bundled.get("flags", [])}
            changed = [{"name": item.get("name"), "default": item.get("default")} for item in legacy.get("flags", []) if isinstance(item, dict) and item.get("name") in bundled_defaults and item.get("default") != bundled_defaults[item.get("name")]]
            if changed:
                user_flag_registry_path().write_text(yaml.safe_dump({"flags": changed}, sort_keys=False), encoding="utf-8")
        for name in names:
            temporary = target_dir / (name + ".tmp")
            shutil.copyfile(source_dir / name, temporary)
            os.replace(temporary, target_dir / name)
        temporary_marker = marker.with_name(marker.name + ".tmp")
        temporary_marker.write_text(version + "\n", encoding="utf-8")
        os.replace(temporary_marker, marker)
    except OSError:
        return False
    return True


def _merge_config(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_config(merged[key], value)
        else:
            merged[key] = value
    return merged


def _write_model_dir_flag(value: Any) -> None:
    target = user_flag_registry_path()
    registry = load_yaml(config_dir() / "run_alphafold_flags.yaml")
    if target.is_file():
        registry = _merge_config(registry, load_yaml(target))
    bundled_model_flag = next(
        (item for item in bundled.get("flags", []) if item.get("name") == "model_dir"),
        None,
    )
    if bundled_model_flag is None:
        raise ValueError("model_dir is missing from bundled run_alphafold_flags.yaml")

    model_flag = next(
        (item for item in registry.get("flags", []) if item.get("name") == "model_dir"),
        None,
    )
    if model_flag is None:
        model_flag = dict(bundled_model_flag)
        registry.setdefault("flags", []).insert(0, model_flag)

    default_value = value or bundled_model_flag.get("default") or ""
    if isinstance(default_value, list):
        default_value = default_value[0] if default_value else ""
    if not isinstance(default_value, str) or not default_value.strip():
        raise ValueError("model_dir must be a non-empty directory path")
    model_path = Path(default_value).expanduser()
    if not model_path.is_dir():
        raise ValueError(
            "model_dir does not exist or is not a directory: {}".format(default_value)
        )
    model_flag["default"] = default_value

    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_dump_flag_yaml(registry), encoding="utf-8")


@lru_cache(maxsize=1)
def load_defaults() -> Dict[str, Any]:
    defaults = load_yaml(config_dir() / "app.yaml")
    defaults.pop("jobs_root", None)

    job_path = config_dir() / "job.yaml"
    if job_path.is_file():
        defaults = _merge_config(defaults, load_yaml(job_path))
    if user_job_settings_path().is_file():
        defaults = _merge_config(defaults, load_yaml(user_job_settings_path()))

    # model_dir is a run_alphafold flag, so its default lives with the flag registry.
    defaults.pop("model_dir", None)
    for item in load_flag_defs().get("flags", []):
        if item.get("name") == "model_dir":
            value = item.get("default")
            if isinstance(value, list):
                value = value[0] if value else None
            if value is not None:
                defaults["model_dir"] = value
            break

    if user_settings_path().is_file():
        settings = load_yaml(user_settings_path())
        if "language" in settings:
            defaults["language"] = settings["language"]
    return defaults


def _write_flag_defaults(overrides: Dict[str, Any]) -> None:
    if not overrides:
        return
    _validate_flag_paths(overrides)
    target = user_flag_registry_path()
    registry = load_yaml(config_dir() / "run_alphafold_flags.yaml")
    if target.is_file():
        registry = _merge_config(registry, load_yaml(target))
    by_name = {item.get("name"): item for item in registry.get("flags", []) if isinstance(item, dict)}
    for name, value in overrides.items():
        if name in by_name and name != "model_dir":
            by_name[name]["default"] = value
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(_dump_flag_yaml(registry), encoding="utf-8")


def save_user_settings(updates: Dict[str, Any]) -> None:
    path_values: Dict[str, Any] = {}
    if "model_dir" in updates:
        path_values["model_dir"] = updates["model_dir"]
    flag_overrides = updates.get("flag_overrides")
    if isinstance(flag_overrides, dict):
        path_values.update(flag_overrides)
    _validate_flag_paths(path_values)

    settings_path = user_settings_path()
    settings = load_yaml(settings_path) if settings_path.is_file() else {}
    # settings.yaml owns the language preference only.
    settings = {"language": settings["language"]} if "language" in settings else {}

    job_path = user_job_settings_path()
    job_settings = load_yaml(job_path) if job_path.is_file() else {}
    for key, value in updates.items():
        if key == "language":
            settings["language"] = value
        elif key == "model_dir":
            _write_model_dir_flag(value)
            job_settings.pop("model_dir", None)
        elif key == "dsub" and isinstance(value, dict):
            job_settings["dsub"] = {**(job_settings.get("dsub") or {}), **value}
        elif key == "flag_overrides" and isinstance(value, dict):
            _write_flag_defaults(value)

    settings_path.parent.mkdir(parents=True, exist_ok=True)
    with settings_path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(settings, f, sort_keys=False)
    job_path.parent.mkdir(parents=True, exist_ok=True)
    with job_path.open("w", encoding="utf-8") as f:
        yaml.safe_dump(job_settings, f, sort_keys=False)
    reload_config()


@lru_cache(maxsize=1)
def load_flag_defs() -> Dict[str, Any]:
    base_path = config_dir() / "run_alphafold_flags.yaml"
    registry = load_yaml(base_path)
    user_path = user_flag_registry_path()
    if not user_path.is_file() or user_path.resolve() == base_path.resolve():
        return registry

    user_registry = load_yaml(user_path)
    user_flags = {
        item.get("name"): item
        for item in user_registry.get("flags", [])
        if isinstance(item, dict) and item.get("name")
    }
    merged_flags = []
    seen = set()
    for item in registry.get("flags", []):
        name = item.get("name")
        merged_flags.append(_merge_config(item, user_flags.get(name, {})))
        seen.add(name)
    merged_flags.extend(
        item for name, item in user_flags.items() if name not in seen
    )
    registry["flags"] = merged_flags
    return registry


def reload_config() -> None:
    load_defaults.cache_clear()
    load_flag_defs.cache_clear()
