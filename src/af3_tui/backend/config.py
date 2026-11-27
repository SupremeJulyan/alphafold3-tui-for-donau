"""Load YAML defaults and flag registry."""

from __future__ import annotations

from contextlib import contextmanager
import fcntl
from functools import lru_cache
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Any, Dict

import yaml

from af3_tui.paths import config_dir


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
    "shards_db_dir": "directory",
    "json_path": "file",
    "output_dir": "directory",
    "pdb_database_path": "directory",
    "jax_compilation_cache_dir": "directory",
}


_MSA_DATABASE_FILES = (
    "bfd-first_non_consensus_sequences.fasta",
    "mgy_clusters_2022_05.fa",
    "uniprot_all_2021_04.fa",
    "uniref90_2022_05.fa",
    "nt_rna_2023_02_23_clust_seq_id_90_cov_80_rep_seq.fasta",
    "rfam_14_9_clust_seq_id_90_cov_80_rep_seq.fasta",
    "rnacentral_active_seq_id_90_cov_80_linclust.fasta",
)


DATABASE_DIRECTORY_FLAGS = ("db_dir", "shards_db_dir")


class DatabaseDirectoryError(ValueError):
    pass


def system_database_directories() -> Dict[str, list[str]]:
    registry = load_yaml(config_dir() / "run_alphafold_flags.yaml")
    return {
        flag["name"]: list(flag["default"])
        for flag in registry["flags"]
        if flag["name"] in DATABASE_DIRECTORY_FLAGS
    }


def split_database_directory_overrides(
    values: Dict[str, Any], defaults: Dict[str, list[str]]
) -> Dict[str, Any]:
    result = dict(values)
    if "shards_db_dir" in values:
        for name in DATABASE_DIRECTORY_FLAGS:
            if result.get(name) == defaults[name]:
                result[name] = []
        return result
    if "db_dir" not in values:
        return result
    paths = values["db_dir"] or []
    if isinstance(paths, str):
        paths = paths.split(",")
    full, shards = [], []
    for path in paths:
        if path in defaults["shards_db_dir"] or _has_shard_database(Path(path).expanduser()):
            shards.append(path)
        else:
            full.append(path)
    result["db_dir"] = [] if full == defaults["db_dir"] else full
    if shards and shards != defaults["shards_db_dir"]:
        result["shards_db_dir"] = shards
    return result


def user_database_directory_overrides() -> Dict[str, Any]:
    flags = load_user_settings().get("flag_overrides") or {}
    return {name: flags[name] for name in DATABASE_DIRECTORY_FLAGS if name in flags}


def _has_shard_database(root: Path) -> bool:
    for name in _MSA_DATABASE_FILES:
        for directory in (root, *root.glob(f"{name}.shards*")):
            manifest_path = directory / "manifest.json"
            if not manifest_path.is_file():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
                count = int(manifest["shard_count"])
                if manifest["shard_prefix"] != name or not 1 <= count <= 576:
                    continue
                if name in _MSA_DATABASE_FILES[:4] and int(manifest["sequence_count_z_value"]) <= 0:
                    continue
                if not all(
                    (directory / f"{name}-{index:05d}-of-{count:05d}").is_file()
                    for index in range(count)
                ):
                    continue
            except (OSError, ValueError, TypeError, KeyError):
                continue
            return True
    return False


def _validate_flag_paths(values: Dict[str, Any]) -> None:
    for name, path_type in _PATH_FLAG_TYPES.items():
        value = values.get(name)
        if value in (None, "", []):
            continue
        paths = value if isinstance(value, (list, tuple)) else [value]
        resolved = []
        for raw_path in paths:
            if not isinstance(raw_path, str) or not raw_path.strip():
                error = DatabaseDirectoryError if name in DATABASE_DIRECTORY_FLAGS else ValueError
                raise error(f"{name} contains an empty or invalid path")
            path = Path(raw_path).expanduser()
            valid = path.is_file() if path_type == "file" else path.is_dir()
            if not valid:
                expected = "an existing file" if path_type == "file" else "an existing directory"
                error = DatabaseDirectoryError if name in DATABASE_DIRECTORY_FLAGS else ValueError
                raise error(f"{name} must point to {expected}: {raw_path}")
            resolved.append(path)
        if name == "db_dir" and not (
            all(any((root / filename).is_file() for root in resolved) for filename in (
                *_MSA_DATABASE_FILES, "pdb_seqres_2022_09_28.fasta",
            ))
            and any((root / "mmcif_files").is_dir() for root in resolved)
        ):
            raise DatabaseDirectoryError("Database directories must contain a complete database.")
        if name == "shards_db_dir" and not all(_has_shard_database(root) for root in resolved):
            raise DatabaseDirectoryError("Each shard directory must contain a valid shard manifest and all its files.")


def load_yaml(path: Path) -> Dict[str, Any]:
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f) or {}
    if not isinstance(data, dict):
        raise ValueError(f"Expected mapping in {path}")
    return data


USER_SETTINGS_VERSION = 1
_EDITABLE_DSUB_FIELDS = ("name", "queue", "nprocs", "nnodes")


def user_settings_path() -> Path:
    return Path.home() / ".af3_tui" / "config" / "overrides.yaml"


def _load_optional_yaml(path: Path) -> Dict[str, Any]:
    try:
        return load_yaml(path)
    except FileNotFoundError:
        return {}


def _system_job_settings() -> Dict[str, Any]:
    return _load_optional_yaml(config_dir() / "job.yaml")


def _system_flag_registry() -> Dict[str, Any]:
    return load_yaml(config_dir() / "run_alphafold_flags.yaml")


def _read_legacy_settings(directory: Path) -> Dict[str, Any]:
    settings = _load_optional_yaml(directory / "settings.yaml")
    job = _load_optional_yaml(directory / "job.yaml")
    registry = _load_optional_yaml(directory / "run_alphafold_flags.yaml")
    flags = {
        flag["name"]: flag["default"]
        for flag in registry.get("flags", [])
        if isinstance(flag, dict) and "name" in flag and "default" in flag
    }
    if "model_dir" not in flags and job.get("model_dir"):
        flags["model_dir"] = job["model_dir"]
    flags = split_database_directory_overrides(flags, system_database_directories())
    overrides: Dict[str, Any] = {"schema_version": USER_SETTINGS_VERSION}
    if "language" in settings:
        overrides["language"] = settings["language"]
    legacy_dsub = job.get("dsub") or {}
    overrides["dsub"] = {key: legacy_dsub[key] for key in _EDITABLE_DSUB_FIELDS if key in legacy_dsub}
    overrides["flag_overrides"] = flags
    return _without_system_defaults(overrides)


def _without_system_defaults(settings: Dict[str, Any]) -> Dict[str, Any]:
    result: Dict[str, Any] = {"schema_version": USER_SETTINGS_VERSION}
    system_language = load_yaml(config_dir() / "app.yaml").get("language", "en")
    if settings.get("language") and settings["language"] != system_language:
        result["language"] = settings["language"]
    system_dsub = _system_job_settings().get("dsub") or {}
    dsub = {
        name: value for name, value in (settings.get("dsub") or {}).items()
        if name in _EDITABLE_DSUB_FIELDS and value != system_dsub.get(name)
    }
    if dsub:
        result["dsub"] = dsub
    system_flags = {flag["name"]: flag.get("default") for flag in _system_flag_registry()["flags"]}
    flags = {
        name: value for name, value in (settings.get("flag_overrides") or {}).items()
        if name in system_flags
        and value is not None
        and value != system_flags[name]
        and (name not in DATABASE_DIRECTORY_FLAGS or bool(value))
    }
    if flags:
        result["flag_overrides"] = flags
    return result


@lru_cache(maxsize=1)
def load_user_settings() -> Dict[str, Any]:
    path = user_settings_path()
    try:
        return _load_versioned_settings(path)
    except FileNotFoundError:
        return _read_legacy_settings(path.parent)


def _load_versioned_settings(path: Path) -> Dict[str, Any]:
    settings = load_yaml(path)
    if settings.get("schema_version") != USER_SETTINGS_VERSION:
        raise ValueError(f"Unsupported user settings schema in {path}")
    return settings


@contextmanager
def _settings_lock(path: Path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_suffix(".lock").open("a", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _write_user_settings(path: Path, settings: Dict[str, Any]) -> None:
    with NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=path.parent, prefix=".overrides-", delete=False,
    ) as stream:
        temporary = Path(stream.name)
        try:
            stream.write(_dump_flag_yaml(settings))
            stream.close()
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def migrate_user_settings() -> bool:
    """Import the legacy configuration once without editing its files."""
    path = user_settings_path()
    if path.is_file():
        return False
    with _settings_lock(path):
        if path.is_file():
            return False
        _write_user_settings(path, _read_legacy_settings(path.parent))
    reload_config()
    return True


def _merge_config(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge_config(merged[key], value)
        else:
            merged[key] = value
    return merged


@lru_cache(maxsize=1)
def load_defaults() -> Dict[str, Any]:
    defaults = _merge_config(load_yaml(config_dir() / "app.yaml"), _system_job_settings())
    defaults.pop("jobs_root", None)
    settings = load_user_settings()
    if "dsub" in settings:
        defaults["dsub"] = {**(defaults.get("dsub") or {}), **settings["dsub"]}
    if "language" in settings:
        defaults["language"] = settings["language"]

    defaults.pop("model_dir", None)
    for flag in load_flag_defs()["flags"]:
        if flag["name"] == "model_dir":
            value = flag.get("default")
            if isinstance(value, list):
                value = value[0] if value else None
            if value is not None:
                defaults["model_dir"] = value
            break
    return defaults


def save_user_settings(updates: Dict[str, Any]) -> None:
    changes = dict(updates)
    flags = dict(changes.get("flag_overrides") or {})
    if "model_dir" in changes:
        flags["model_dir"] = changes.pop("model_dir")
    changes["flag_overrides"] = flags
    validation_error = None
    try:
        _validate_flag_paths(flags)
    except DatabaseDirectoryError as exc:
        validation_error = exc
        changes = {"flag_overrides": dict.fromkeys(DATABASE_DIRECTORY_FLAGS)}

    path = user_settings_path()
    with _settings_lock(path):
        try:
            current = _load_versioned_settings(path)
        except FileNotFoundError:
            current = _read_legacy_settings(path.parent)
        overrides = _without_system_defaults(changes)
        updated = dict(current)
        if "language" in changes:
            updated.pop("language", None)
        for section in ("dsub", "flag_overrides"):
            effective = dict(updated.pop(section, {}))
            for name in changes.get(section, {}):
                effective.pop(name, None)
            effective.update(overrides.pop(section, {}))
            if effective:
                updated[section] = effective
        updated.update(overrides)
        if updated != current or not path.is_file():
            _write_user_settings(path, updated)
    reload_config()
    if validation_error is not None:
        raise validation_error


@lru_cache(maxsize=1)
def load_flag_defs() -> Dict[str, Any]:
    registry = _system_flag_registry()
    overrides = load_user_settings().get("flag_overrides") or {}
    for flag in registry["flags"]:
        name = flag["name"]
        if name in overrides:
            flag["default"] = overrides[name]
    return registry


def reload_config() -> None:
    load_user_settings.cache_clear()
    load_defaults.cache_clear()
    load_flag_defs.cache_clear()
