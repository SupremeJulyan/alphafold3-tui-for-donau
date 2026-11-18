"""Submit materialized jobs via Donau dsub."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from af3_tui.backend.config import load_defaults
from af3_tui.backend.models import JobSpec
from af3_tui.backend.store import JobStore


@dataclass
class SubmitResult:
    ok: bool
    job_dir: Path
    dsub_job_id: Optional[str]
    message: str
    dry_run: bool = False


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class DsubSubmitter:
    def __init__(self, store: Optional[JobStore] = None) -> None:
        self.store = store or JobStore()
        self._store_explicit = store is not None
        defaults = load_defaults()
        dsub_cfg = defaults.get("dsub") or {}
        self.dsub_bin = dsub_cfg.get("binary") or "dsub"
        configured_dkill = dsub_cfg.get("kill_binary")
        sibling_dkill = Path(self.dsub_bin).with_name("dkill")
        self.dkill_bin = configured_dkill or (
            str(sibling_dkill) if sibling_dkill.is_file() else "dkill"
        )
        configured_djob = dsub_cfg.get("status_binary")
        sibling_djob = Path(self.dsub_bin).with_name("djob")
        self.djob_bin = configured_djob or (
            str(sibling_djob) if sibling_djob.is_file() else "djob"
        )

    def stop_job(self, dsub_job_id: str) -> str:
        """Request Donau to stop a submitted job using dkill."""
        if not re.fullmatch(r"\d+", dsub_job_id):
            raise ValueError(f"Invalid Donau job ID: {dsub_job_id!r}")
        if not Path(self.dkill_bin).is_file() and shutil.which(self.dkill_bin) is None:
            raise FileNotFoundError(f"dkill binary not found: {self.dkill_bin}")
        proc = subprocess.run(
            [self.dkill_bin, "-y", dsub_job_id],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                (proc.stderr or proc.stdout or f"dkill exited {proc.returncode}").strip()
            )
        return (proc.stdout or proc.stderr or "Stop request accepted.").strip()

    def query_status(self, dsub_job_id: str) -> str:
        """Return the scheduler state for one submitted Donau job."""
        return self.query_job_info(dsub_job_id)["state"]

    def query_job_info(self, dsub_job_id: str) -> dict[str, Any]:
        """Return scheduler state and available start/end timing fields."""
        if not re.fullmatch(r"\d+", dsub_job_id):
            raise ValueError(f"Invalid Donau job ID: {dsub_job_id!r}")
        proc = subprocess.run(
            [self.djob_bin, "-J", dsub_job_id],
            capture_output=True,
            text=True,
            check=False,
            timeout=15,
        )
        if proc.returncode != 0:
            raise RuntimeError(
                (proc.stderr or proc.stdout or f"djob exited {proc.returncode}").strip()
            )
        try:
            response = json.loads(proc.stdout)
            if response.get("errorData"):
                raise RuntimeError(str(response["errorData"]))
            jobs = response.get("data", {}).get("successData", [])
            job = jobs[0] if jobs else None
            state = job.get("state") if isinstance(job, dict) else None
        except (json.JSONDecodeError, AttributeError, IndexError, KeyError, TypeError) as exc:
            raise RuntimeError(f"Could not parse djob response: {exc}") from exc
        if not isinstance(state, str) or not state:
            raise RuntimeError(f"Donau returned no state for job {dsub_job_id}")
        return {
            "state": state.upper(),
            "start_time": job.get("startTime"),
            "end_time": job.get("endTime"),
            "wallclock_duration": job.get("jobWallclockDuration"),
        }

    @staticmethod
    def local_status(donau_state: str) -> str:
        """Map Donau scheduler states to history categories."""
        state = donau_state.upper()
        if state in {"SUCCEEDED", "SUCCESS", "COMPLETED", "DONE"}:
            return "completed"
        if state in {"FAILED", "CANCELLED", "CANCELED", "STOPPED", "ERROR"}:
            return "failed"
        if state in {
            "SUBMITTED",
            "PENDING",
            "WAITING",
            "QUEUED",
            "RUNNING",
            "SUSPENDED",
            "STARTING",
        }:
            return "running"
        raise ValueError(f"Unrecognized Donau job state: {donau_state}")

    def submit(
        self,
        spec: JobSpec,
        *,
        dry_run: bool = False,
        job_dir: Optional[Path] = None,
    ) -> SubmitResult:
        if not spec.entities:
            return SubmitResult(
                ok=False,
                job_dir=Path("."),
                dsub_job_id=None,
                message="No entities to submit",
            )

        store = self.store
        if not self._store_explicit and spec.jobs_root:
            store = JobStore(root=Path(spec.jobs_root).expanduser())
        job_dir = store.materialize(spec, job_dir=job_dir)
        script = job_dir / "job_run.sh"

        if dry_run:
            store.update_status(job_dir, "prepared", extra={"dry_run": True})
            return SubmitResult(
                ok=True,
                job_dir=job_dir,
                dsub_job_id=None,
                message=f"Dry-run: wrote {job_dir}",
                dry_run=True,
            )

        binary = self.dsub_bin
        if not Path(binary).is_file() and shutil.which(binary) is None:
            store.update_status(
                job_dir,
                "error",
                extra={"error": f"dsub binary not found: {binary}"},
            )
            return SubmitResult(
                ok=False,
                job_dir=job_dir,
                dsub_job_id=None,
                message=f"dsub binary not found: {binary}",
            )

        try:
            proc = subprocess.run(
                [binary, "--script", str(script.name)],
                cwd=str(job_dir),
                capture_output=True,
                text=True,
                check=False,
            )
        except OSError as exc:
            store.update_status(job_dir, "error", extra={"error": str(exc)})
            return SubmitResult(
                ok=False,
                job_dir=job_dir,
                dsub_job_id=None,
                message=str(exc),
            )

        combined = (proc.stdout or "") + "\n" + (proc.stderr or "")
        dsub_id = _parse_dsub_job_id(combined)
        if proc.returncode != 0:
            store.update_status(
                job_dir,
                "submit_failed",
                dsub_job_id=dsub_id,
                extra={
                    "submit_output": combined.strip(),
                    "submitted_at": _utc_now(),
                },
            )
            return SubmitResult(
                ok=False,
                job_dir=job_dir,
                dsub_job_id=dsub_id,
                message=combined.strip() or f"dsub exit {proc.returncode}",
            )

        store.update_status(
            job_dir,
            "submitted",
            dsub_job_id=dsub_id,
            extra={
                "submit_output": combined.strip(),
                "submitted_at": _utc_now(),
            },
        )
        return SubmitResult(
            ok=True,
            job_dir=job_dir,
            dsub_job_id=dsub_id,
            message=combined.strip() or "submitted",
        )


def _parse_dsub_job_id(text: str) -> Optional[str]:
    # Common patterns: "Job <id> is submitted" / "JOBID=..."
    patterns = [
        r"Submit\s+job\s+<(\d+)>\s+successfully",
        r"Job\s+(\d+)\s+is\s+submitted",
        r"job[_\s-]?id[=:\s]+(\d+)",
        r"JOBID[=:\s]+(\d+)",
        r"submitted.*?(\d{5,})",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE | re.DOTALL)
        if m:
            return m.group(1)
    return None
