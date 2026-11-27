from pathlib import Path

from af3_tui.backend.models import JobSpec
from af3_tui.screens.history import HistoryScreen, tr


def test_bh_history_reads_launcher_stdout(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    screen = HistoryScreen(JobSpec(jobs_root=str(tmp_path / "tui-jobs")))
    log_root = tmp_path / "jobs" / "lx-run"
    request_dir = log_root / "request-test"
    request_dir.mkdir(parents=True)
    (log_root / "2290114").symlink_to(request_dir.name, target_is_directory=True)
    meta = {
        "job_id": "local-job",
        "dsub_job_id": "2290114",
        "spec": {"af3_version": "bh", "dsub": {"stdout": "af3_out_%J.log"}},
    }

    assert screen._log_text(meta, "in_progress") == tr("Waiting for stdout log.")
    (request_dir / "stdout.log").write_text("BH job output\n", encoding="utf-8")
    assert screen._log_text(meta, "in_progress").endswith("BH job output")

    meta["spec"]["af3_version"] = "hw"
    assert screen._stdout_path(meta) == (
        screen.store.root / "local-job" / "af3_out_2290114.log"
    )
