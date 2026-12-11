import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest


@pytest.mark.parametrize(
    ("inference_state", "expected_status", "outcome"),
    [("SUCCEEDED", "completed", "success"), ("FAILED", "failed", "failed")],
)
def test_workflow_continues_after_submitting_process_exits(
    tmp_path, inference_state, expected_status, outcome
):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    commands = {
        "dsub": """
from pathlib import Path
Path("output/af3-job.json").write_text("{}")
print("Submit job <12341> successfully")
""",
        "djob": """
import json
import os
import sys
from pathlib import Path
import time
for _ in range(120):
    if Path(os.environ["SUBMITTER_EXITED"]).exists():
        job_id = sys.argv[-1]
        if job_id == "12341":
            job = {"state": "SUCCEEDED", "jobWallclockDuration": 12}
        else:
            assert job_id == "12342"
            job = {"state": os.environ["INFERENCE_STATE"], "jobWallclockDuration": 45}
        print(json.dumps({"data": {"successData": [job]}}))
        break
    time.sleep(0.05)
else:
    raise SystemExit("The submitting process did not exit")
""",
        "bash": """
import json
import os
from pathlib import Path
assert Path(os.environ["SUBMITTER_EXITED"]).exists()
print(json.dumps({"job_id": "12342"}))
""",
    }
    for name, code in commands.items():
        command = bin_dir / name
        command.write_text(f"#!{sys.executable}\n" + code)
        command.chmod(0o755)

    jobs = tmp_path / "jobs"
    submitter_exited = tmp_path / "submitter-exited"
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join(sys.path),
        "PATH": os.pathsep.join([str(bin_dir), os.environ["PATH"]]),
        "SUBMITTER_EXITED": str(submitter_exited),
        "INFERENCE_STATE": inference_state,
    }
    result = subprocess.run(
        [sys.executable, "-c", """
import sys
from pathlib import Path
from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.store import JobStore

submitter = DsubSubmitter(JobStore(root=Path(sys.argv[1])))
submitter.dsub_bin = "dsub"
submitter.djob_bin = "djob"
spec = JobSpec(af3_version="bh", entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="AC")])
result = submitter.submit(spec)
assert result.ok and result.dsub_job_id is None, result
print(result.job_dir)
""", str(jobs)],
        env=env, capture_output=True, text=True, check=True, timeout=10,
    )
    job_dir = Path(result.stdout.strip())
    submitter_exited.touch()
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        meta = json.loads((job_dir / "meta.json").read_text())
        if meta["status"] in {"completed", "failed", "submit_failed"}:
            break
        time.sleep(0.05)
    log = (job_dir / "submission_worker.log").read_text()
    assert meta["status"] == expected_status, log
    assert meta["preparation_dsub_job_id"] == "12341"
    assert meta["dsub_job_id"] == "12342"
    summary = f"AF3 timing: search=12s inference=45s total=57s status={outcome}"
    assert meta["timing_summary"] == summary
    assert [line for line in log.splitlines() if line.startswith("AF3 timing:")] == [summary]


def test_history_refreshes_when_background_submission_fails(tmp_path, monkeypatch):
    import asyncio
    from types import SimpleNamespace

    from af3_tui.backend.models import JobSpec
    from af3_tui.screens.history import HistoryScreen

    spec = JobSpec(jobs_root=str(tmp_path))

    async def create_screen():
        return HistoryScreen(spec)

    loop = asyncio.new_event_loop()
    try:
        screen = loop.run_until_complete(create_screen())
    finally:
        loop.close()
    job_dir = screen.store.create_job_dir(spec)
    screen.store.update_status(job_dir, "pending", extra={"workflow_log": "worker.log"})
    screen._history_snapshot = screen._history_jobs()
    screen.store.update_status(job_dir, "submit_failed", extra={"submit_output": "mock failure"})
    results = []
    app = SimpleNamespace(call_from_thread=lambda callback, *args: results.append(args))
    monkeypatch.setattr(HistoryScreen, "app", property(lambda self: app))

    screen._query_and_sync_donau_statuses()

    assert results == [(True, [], False)]
