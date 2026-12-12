"""Job working directories and metadata."""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from af3_tui.backend.config import load_defaults, system_database_directories
from af3_tui.backend.flags import FlagRegistry
from af3_tui.backend.json_builder import write_af3_json
from af3_tui.backend.models import JobSpec, validate_job_name
from af3_tui.backend.script import resolve_model_dir, write_job_run_sh
from af3_tui.paths import default_jobs_root, project_root


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _slug(name: str) -> str:
    s = re.sub(r"[^\w.\-]+", "_", name).strip("_")
    return (s or "job")[:80]


def parse_bh_job_id(output: str) -> Optional[str]:
    """Read the job ID from the BH launcher's JSON response."""
    for line in output.splitlines():
        if not line.lstrip().startswith("{"):
            continue
        try:
            response = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(response, dict):
            job_id = str(response.get("job_id", ""))
            if re.fullmatch(r"[0-9]+", job_id):
                return job_id
    return None


def editable_job_spec(meta: Dict[str, Any]) -> JobSpec:
    """Restore editing intent, never a materialized job's resolved defaults."""
    raw = dict(meta["spec"])
    if "explicit_model_dir" in meta:
        raw["model_dir"] = meta["explicit_model_dir"]
    elif raw.get("model_dir") == load_defaults().get("model_dir"):
        raw["model_dir"] = None
    if meta.get("settings_version") != 2:
        flags = dict(raw.get("flag_overrides") or {})
        current = FlagRegistry.from_config().resolve_defaults()
        directories = system_database_directories()
        # Legacy metadata lacks provenance. Recognize known bundled defaults,
        # retaining arbitrary custom directories and non-default option values.
        historical_shards = set()
        for value in directories.get("shards_db_dir", []):
            path = Path(value)
            if path.name in {"public_databases_shards_64", "public_databases_shards_72"}:
                historical_shards.update(str(path.with_name(f"public_databases_shards_{count}"))
                                         for count in (64, 72))
        for name, value in list(flags.items()):
            old_bundled_shards = (
                name == "shards_db_dir" and isinstance(value, list) and bool(value)
                and all(path in historical_shards for path in value)
            )
            if (name in current and value == current[name]) or old_bundled_shards:
                flags.pop(name)
        raw["flag_overrides"] = flags
    return JobSpec.model_validate(raw)


class JobStore:
    def __init__(self, root: Optional[Path] = None) -> None:
        configured_root = root or default_jobs_root()
        self.root = Path(configured_root).expanduser()
        if not self.root.is_absolute():
            self.root = project_root() / self.root
        self.root.mkdir(parents=True, exist_ok=True)
        self._summary_cache: Dict[Path, tuple[tuple[int, int, int], Dict[str, Any]]] = {}

    def create_job_dir(self, spec: JobSpec) -> Path:
        validate_job_name(spec.name)
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"{stamp}_{_slug(spec.name)}_{uuid.uuid4().hex[:6]}"
        job_dir = self.root / job_id
        (job_dir / "input").mkdir(parents=True)
        (job_dir / "output").mkdir(parents=True)
        (job_dir / "local_af3_tmp").mkdir(parents=True)
        return job_dir

    def materialize(
        self,
        spec: JobSpec,
        job_dir: Optional[Path] = None,
        *,
        inference_input: Optional[Path] = None,
        prepared_output: Optional[Path] = None,
    ) -> Path:
        """Write input JSON, job_run.sh, and meta.json under job_dir."""
        validate_job_name(spec.name)
        input_spec = spec
        registry = FlagRegistry.from_config()
        flags = registry.resolve_defaults(spec.flag_overrides)
        for name in ("json_path", "output_dir", "model_dir", "run_data_pipeline", "run_inference"):
            if name not in spec.flag_overrides:
                flags.pop(name, None)
        spec = spec.model_copy(update={
            "model_dir": resolve_model_dir(spec),
            "flag_overrides": flags,
        })
        job_dir = job_dir or self.create_job_dir(spec)
        json_name = f"{spec.name}.json"
        json_rel = f"./input/{json_name}"
        json_path = job_dir / "input" / json_name
        write_af3_json(spec, json_path, target_script=spec.af3_version, preparation=not spec.run_inference)
        if spec.uses_bh_launcher and spec.inferred_run_data_pipeline:
            # The shared search parser accepts HW input. Keep the original BH JSON for history.
            search_json = job_dir / "input" / "search" / json_name
            seeds = json.loads(json_path.read_text(encoding="utf-8"))["modelSeeds"]
            search_spec = spec.model_copy(update={"model_seeds": seeds})
            write_af3_json(search_spec, search_json, preparation=True)
            json_rel = "./input/search/" + json_name

        output_path = Path(spec.output_dir).expanduser().resolve() if spec.output_dir else job_dir / "output"
        output_path.mkdir(parents=True, exist_ok=True)
        write_job_run_sh(
            spec,
            job_dir / "job_run.sh",
            json_path=str(inference_input) if inference_input is not None else json_rel,
            output_dir=str(output_path) if spec.output_dir else "./output",
            prepared_output=str(prepared_output) if prepared_output is not None else None,
            tmp_base="./local_af3_tmp",
            registry=registry,
        )

        meta = {
            "job_id": job_dir.name,
            "name": spec.name,
            "created_at": _utc_now(),
            "status": "prepared",
            "submission_method": "dsub",
            "dsub_job_id": None,
            "spec": input_spec.model_dump(mode="json"),
            "settings_version": 2,
            "resolved_flags": flags,
            "resolved_model_dir": spec.model_dir,
            "explicit_model_dir": input_spec.model_dir,
            "paths": {
                "job_dir": str(job_dir),
                "json": str(json_path),
                "script": str(job_dir / "job_run.sh"),
                "output": str(output_path),
            },
        }
        if prepared_output is not None:
            meta["paths"]["prepared_input"] = str(prepared_output)
            meta["hidden_from_history"] = True
        self.write_meta(job_dir, meta)
        return job_dir

    def save_draft(self, spec: JobSpec) -> Path:
        """Persist a named draft in the local job history."""
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        job_id = f"{stamp}_{_slug(spec.name)}_{uuid.uuid4().hex[:6]}"
        job_dir = self.root / job_id
        job_dir.mkdir(parents=True)
        self.write_meta(
            job_dir,
            {
                "job_id": job_id,
                "name": spec.name,
                "created_at": _utc_now(),
                "explicit_model_dir": spec.model_dir,
                "status": "saved_draft",
                "dsub_job_id": None,
                "spec": spec.model_dump(mode="json"),
                "settings_version": 2,
                "paths": {},
            },
        )
        return job_dir

    @property
    def current_draft_dir(self) -> Path:
        """Stable location for the automatically saved composer draft."""
        return self.root / "current_draft"

    def save_current_draft(self, spec: JobSpec) -> Path:
        """Create or replace the hidden draft restored when the TUI starts."""
        job_dir = self.current_draft_dir
        job_dir.mkdir(parents=True, exist_ok=True)
        previous = self.read_meta(job_dir)
        self.write_meta(
            job_dir,
            {
                "job_id": "current_draft",
                "explicit_model_dir": spec.model_dir,
                "name": spec.name,
                "created_at": previous.get("created_at", _utc_now()),
                "updated_at": _utc_now(),
                "status": "saved_draft",
                "dsub_job_id": None,
                "hidden_from_history": True,
                "spec": spec.model_dump(mode="json"),
                "settings_version": 2,
                "paths": {},
            },
        )
        return job_dir

    def clear_current_draft(self) -> None:
        """Remove the automatically saved composer draft."""
        (self.current_draft_dir / "meta.json").unlink(missing_ok=True)

    def load_current_draft(self) -> Optional[JobSpec]:
        """Load the hidden composer draft, or return None when it is unavailable."""
        try:
            meta = self.read_meta(self.current_draft_dir)
            raw_spec = meta.get("spec")
            if meta.get("status") != "saved_draft" or not isinstance(raw_spec, dict):
                return None
            return editable_job_spec(meta)
        except (OSError, TypeError, ValueError):
            return None

    def write_meta(self, job_dir: Path, meta: Dict[str, Any]) -> None:
        path = job_dir / "meta.json"
        temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("x", encoding="utf-8") as f:
                json.dump(meta, f, indent=2)
                f.write("\n")
            temporary.replace(path)
        finally:
            temporary.unlink(missing_ok=True)

    def read_meta(self, job_dir: Path, *, require_existing: bool = False) -> Dict[str, Any]:
        path = job_dir / "meta.json"
        try:
            with path.open("r", encoding="utf-8") as f:
                meta = json.load(f)
        except FileNotFoundError:
            if require_existing:
                raise
            return {"job_id": job_dir.name, "status": "unknown"}
        if not meta.get("dsub_job_id") and (meta.get("spec") or {}).get("af3_version") == "bh":
            job_id = parse_bh_job_id(meta.get("submit_output") or "")
            if job_id is not None:
                meta["dsub_job_id"] = job_id
        return meta

    def update_status(
        self,
        job_dir: Path,
        status: str,
        *,
        dsub_job_id: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
        require_existing: bool = False,
    ) -> Dict[str, Any]:
        meta = self.read_meta(job_dir, require_existing=require_existing)
        current_id = meta.get("dsub_job_id")
        if require_existing and current_id and dsub_job_id and str(current_id) != dsub_job_id:
            raise ValueError(f"Donau job ID changed for {job_dir.name}; refresh again")
        meta["status"] = status
        meta["updated_at"] = _utc_now()
        if dsub_job_id is not None:
            meta["dsub_job_id"] = dsub_job_id
        if extra:
            meta.update(extra)
        self.write_meta(job_dir, meta)
        return meta

    def list_jobs(
        self, *, include_hidden: bool = False, summary_only: bool = False
    ) -> List[Dict[str, Any]]:
        jobs: List[Dict[str, Any]] = []
        if not self.root.is_dir():
            return jobs
        for child in sorted(self.root.iterdir(), reverse=True):
            if summary_only:
                meta = self._job_summary(child)
                if meta is not None:
                    jobs.append(meta)
            elif child.is_dir() and (child / "meta.json").is_file():
                jobs.append(self.read_meta(child))
        if include_hidden:
            return jobs
        # Older BH submissions left their linked preparation jobs visible.
        preparation_ids = {
            str(meta["preparation_dsub_job_id"])
            for meta in jobs
            if meta.get("preparation_dsub_job_id")
        }
        return [
            meta for meta in jobs
            if not meta.get("hidden_from_history")
            and not (
                (meta.get("spec") or {}).get("run_inference") is False
                and str(meta.get("dsub_job_id")) in preparation_ids
            )
        ]

    def _job_summary(self, job_dir: Path) -> Optional[Dict[str, Any]]:
        try:
            stat = (job_dir / "meta.json").stat()
        except (FileNotFoundError, NotADirectoryError):
            self._summary_cache.pop(job_dir, None)
            return None
        version = (stat.st_ino, stat.st_mtime_ns, stat.st_size)
        cached = self._summary_cache.get(job_dir)
        if cached is not None and cached[0] == version:
            return cached[1]

        meta = self.read_meta(job_dir)
        spec = meta.get("spec") or {}
        meta["spec"] = {
            key: spec[key] for key in ("af3_version", "run_inference", "dsub") if key in spec
        }
        self._summary_cache[job_dir] = (version, meta)
        return meta

    def submitted_today(self) -> int:
        """Confirmed jobs created today; drafts and prepared jobs do not count."""
        today = datetime.now().date()
        used = 0
        for meta in self.list_jobs(include_hidden=True, summary_only=True):
            if meta.get("status") in (None, "saved_draft", "prepared"):
                continue
            created = str(meta.get("created_at") or "")
            try:
                moment = datetime.strptime(created, "%Y-%m-%dT%H:%M:%SZ").replace(
                    tzinfo=timezone.utc
                )
            except ValueError:
                continue
            if moment.astimezone().date() == today:
                used += 1
        return used

    def remaining_jobs(self, daily_limit: Optional[int] = None) -> Optional[int]:
        """Remaining daily job quota; ``None`` means unlimited (no cap)."""
        if daily_limit is None:
            quota = load_defaults().get("quota") or {}
            configured = quota.get("daily_jobs")
            if configured is None:
                return None
            daily_limit = int(configured)
        return max(0, int(daily_limit) - self.submitted_today())

    def rename_job(self, job_id: str, name: str) -> Dict[str, Any]:
        """Rename one stored job and keep its reusable spec in sync."""
        job_dir = self._stored_job_dir(job_id)
        if not name.strip():
            raise ValueError("Job name cannot be empty")
        meta = self.read_meta(job_dir)
        normalized_name = JobSpec(name=name).name
        meta["name"] = normalized_name
        if isinstance(meta.get("spec"), dict):
            meta["spec"]["name"] = normalized_name
        self.write_meta(job_dir, meta)
        return meta

    def delete_job(self, job_id: str) -> None:
        """Remove a job from history while keeping its files on disk."""
        job_dir = self._stored_job_dir(job_id)
        meta = self.read_meta(job_dir)
        meta["hidden_from_history"] = True
        self.write_meta(job_dir, meta)

    def _stored_job_dir(self, job_id: str) -> Path:
        if not job_id or Path(job_id).name != job_id or job_id in {".", ".."}:
            raise ValueError("Invalid job ID")
        job_dir = self.job_dir_for(job_id)
        if job_dir.resolve().parent != self.root.resolve():
            raise ValueError("Job path is outside the job store")
        if not (job_dir / "meta.json").is_file():
            raise FileNotFoundError(f"Job not found: {job_id}")
        return job_dir

    def job_dir_for(self, job_id: str) -> Path:
        return self.root / job_id
