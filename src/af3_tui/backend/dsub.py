"""Submit materialized jobs via Donau dsub."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from threading import Thread
from typing import Any, Optional

from af3_tui.backend.chemistry import validate_execution_compatibility
from af3_tui.backend.config import load_defaults
from af3_tui.backend.models import EntityType, JobSpec, job_name_error
from af3_tui.backend.store import JobStore, parse_bh_job_id
from af3_tui.backend.timing import format_timing


@dataclass
class SubmitResult:
    ok: bool
    job_dir: Path
    dsub_job_id: Optional[str]
    message: str
    dry_run: bool = False
    background: bool = False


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
        name_error = job_name_error(spec.name)
        if name_error:
            return SubmitResult(False, job_dir or Path("."), None, name_error)
        if not spec.entities:
            return SubmitResult(
                ok=False,
                job_dir=Path("."),
                dsub_job_id=None,
                message="No entities to submit",
            )

        spec = spec.model_copy(update={"entities": list(spec.entities)})
        spec.discard_stale_search_results()
        if spec.run_inference:
            try:
                validate_execution_compatibility(spec)
            except ValueError as exc:
                return SubmitResult(False, job_dir or Path("."), None, str(exc))
        for index, entity in enumerate(spec.entities, start=1):
            if (
                entity.entity_type == EntityType.PROTEIN
                and entity.has_unpaired_msa != entity.has_paired_msa
            ):
                return SubmitResult(
                    ok=False,
                    job_dir=job_dir or Path("."),
                    dsub_job_id=None,
                    message=(
                        f"Protein entity {index}: provide both unpaired and paired MSA "
                        "or leave both unset for automatic search. Use an empty string "
                        "to explicitly skip one MSA."
                    ),
                )

        store = self.store
        if not self._store_explicit and spec.jobs_root:
            store = JobStore(root=Path(spec.jobs_root).expanduser())
        preparation_dir = None
        prepared_input = None
        if spec.uses_bh_launcher and spec.inferred_run_data_pipeline:
            preparation = spec.model_copy(update={"run_inference": False, "output_dir": None})
            preparation_dir = store.create_job_dir(preparation)
            prepared_input = preparation_dir.resolve() / "output" / f"{spec.name}.json"
            store.materialize(preparation, job_dir=preparation_dir, prepared_output=prepared_input)
            job_dir = store.materialize(spec, job_dir=job_dir, inference_input=prepared_input)
        else:
            job_dir = store.materialize(spec, job_dir=job_dir)

        if dry_run:
            if preparation_dir is not None:
                store.update_status(preparation_dir, "prepared", extra={"dry_run": True})
            store.update_status(job_dir, "prepared", extra={"dry_run": True})
            return SubmitResult(
                ok=True,
                job_dir=job_dir,
                dsub_job_id=None,
                message=f"Dry-run: wrote {job_dir}",
                dry_run=True,
            )

        if preparation_dir is not None and prepared_input is not None:
            return self._start_workflow(store, job_dir, preparation_dir, prepared_input)

        return self._submit_materialized(store, job_dir, uses_bh_launcher=spec.uses_bh_launcher)

    def _start_workflow(
        self, store: JobStore, job_dir: Path, preparation_dir: Path, prepared_input: Path
    ) -> SubmitResult:
        log_path = job_dir / "submission_worker.log"
        store.update_status(job_dir, "pending", extra={"workflow_log": str(log_path)})
        command = [
            sys.executable, "-m", "af3_tui.backend.submission_worker",
            str(job_dir.resolve()), str(preparation_dir.resolve()), str(prepared_input),
            self.dsub_bin, self.djob_bin,
        ]
        try:
            with log_path.open("ab") as log:
                process = subprocess.Popen(
                    command, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT,
                    start_new_session=True,
                )
        except OSError as exc:
            message = f"Could not start background submission: {exc}"
            store.update_status(job_dir, "submit_failed", extra={"submit_output": message})
            return SubmitResult(False, job_dir, None, message)

        # Reap the child while the TUI is open, without waiting for it on exit.
        Thread(target=process.wait, daemon=True).start()
        return SubmitResult(
            True, job_dir, None, "Background submission started.", background=True
        )

    def run_workflow(
        self, store: JobStore, job_dir: Path, preparation_dir: Path, prepared_input: Path
    ) -> int:
        search = None
        try:
            result = self._submit_materialized(store, preparation_dir)
            dependency = result.dsub_job_id
            if not result.ok or dependency is None:
                raise RuntimeError(f"Could not submit preprocessing or obtain its job ID: {result.message}")
            store.update_status(job_dir, "running", extra={"preparation_dsub_job_id": dependency})
            search = {}  # Submitted, but duration is unknown until Donau reports a final state.
            search = self._wait_for_job(dependency, "preprocessing")
            state = search["state"]
            status = self.local_status(state)
            store.update_status(preparation_dir, status, extra=self._scheduler_fields(search))
            if status == "failed":
                raise RuntimeError(f"Preprocessing job {dependency} ended in state {state}")
            if not prepared_input.is_file():
                raise RuntimeError(f"Preprocessing output is missing: {prepared_input}")
            result = self._submit_materialized(store, job_dir, uses_bh_launcher=True)
            if not result.ok or result.dsub_job_id is None:
                raise RuntimeError(f"Could not submit inference or obtain its job ID: {result.message}")
        except Exception as exc:
            summary = format_timing(search, None, succeeded=False)
            print(summary, flush=True)
            store.update_status(job_dir, "submit_failed", extra={
                "submit_output": str(exc), "timing_summary": summary,
            })
            raise

        print(result.message, flush=True)
        try:
            inference = self._wait_for_job(result.dsub_job_id, "inference", interval=10, error_limit=12)
        except RuntimeError as exc:
            # A monitoring error does not mean the submitted Donau job failed.
            print(f"Workflow timing unavailable: {exc}", file=sys.stderr, flush=True)
            return 1
        status = self.local_status(inference["state"])
        summary = format_timing(search, inference, succeeded=status == "completed")
        print(summary, flush=True)
        store.update_status(job_dir, status, extra={
            **self._scheduler_fields(inference), "timing_summary": summary,
        })
        return 0 if status == "completed" else 1

    @staticmethod
    def _scheduler_fields(info: dict[str, Any]) -> dict[str, Any]:
        fields = {
            "donau_state": "state", "scheduler_start_time": "start_time",
            "scheduler_end_time": "end_time", "job_wallclock_duration": "wallclock_duration",
        }
        return {target: info[source] for target, source in fields.items() if info.get(source) is not None}

    def _wait_for_job(
        self, job_id: str, stage: str, *, interval: int = 5, error_limit: int = 3
    ) -> dict[str, Any]:
        consecutive_errors = 0
        while True:
            try:
                info = self.query_job_info(job_id)
                status = self.local_status(info["state"])
            except (OSError, RuntimeError, ValueError, subprocess.TimeoutExpired) as exc:
                consecutive_errors += 1
                if consecutive_errors >= error_limit:
                    raise RuntimeError(f"Could not check {stage} job {job_id}: {exc}") from exc
            else:
                consecutive_errors = 0
                if status != "running":
                    return info
            time.sleep(interval)

    def _submit_materialized(
        self,
        store: JobStore,
        job_dir: Path,
        *,
        uses_bh_launcher: bool = False,
    ) -> SubmitResult:
        binary = "bash" if uses_bh_launcher else self.dsub_bin
        if not Path(binary).is_file() and shutil.which(binary) is None:
            error = f"Submission binary not found: {binary}"
            store.update_status(
                job_dir,
                "error",
                extra={"error": error},
            )
            return SubmitResult(
                ok=False,
                job_dir=job_dir,
                dsub_job_id=None,
                message=error,
            )

        command = [binary]
        if not uses_bh_launcher:
            command.append("--script")
        command.append("job_run.sh")
        try:
            proc = subprocess.run(
                command,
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
        dsub_id = parse_bh_job_id(proc.stdout or "") if uses_bh_launcher else None
        if dsub_id is None:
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
                message=combined.strip() or f"{binary} exit {proc.returncode}",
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
