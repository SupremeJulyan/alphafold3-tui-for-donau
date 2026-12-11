import asyncio
import json
from pathlib import Path
import shlex
from types import SimpleNamespace

import pytest
from textual.app import App
from textual.widgets import Select, Static

from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.screens.history import HistoryScreen, tr


@pytest.fixture(autouse=True)
def isolated_event_loop_policy():
    original = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        yield
    finally:
        loop.close()
        asyncio.set_event_loop_policy(original)


def test_hw_job_remains_in_progress_when_prepared_input_appears(tmp_path):
    spec = JobSpec(
        name="combined",
        jobs_root=str(tmp_path),
        entities=[EntitySpec(sequence="AC", entity_type=EntityType.PROTEIN)],
    )
    screen = HistoryScreen(spec)
    job_dir = screen.store.materialize(spec)
    screen.store.update_status(job_dir, "running", extra={"search_required": True})
    assert screen._history_jobs()[0]["phase"] == "in_progress"

    (job_dir / "local_af3_tmp" / "combined.json").write_text("{}")
    assert screen._history_jobs()[0]["phase"] == "in_progress"


def test_stage_filters_and_row_labels(tmp_path, monkeypatch):
    spec = JobSpec(af3_version="bh", jobs_root=str(tmp_path))
    screen = HistoryScreen(spec)
    searching = {
        "job_id": "bh-search", "status": "running", "spec": {"af3_version": "bh"},
        "preparation_dsub_job_id": "1001",
    }
    inferring = {**searching, "job_id": "bh-inference", "dsub_job_id": "1002"}
    preparation_only = {
        "job_id": "prepare-only", "status": "running",
        "spec": {"af3_version": "bh", "run_inference": False},
    }
    hw = {"job_id": "hw", "status": "running", "spec": {"af3_version": "hw"}}
    screen._history_snapshot = [searching, inferring, preparation_only, hw]
    monkeypatch.setattr(screen, "_reload_history", lambda: None)
    monkeypatch.setattr(screen, "_sync_donau_statuses", lambda: None)

    assert tr("Searching") in screen._row_label(searching)
    assert tr("Searching") in screen._row_label(preparation_only)
    assert tr("Running inference") in screen._row_label(inferring)
    assert tr("In progress") in screen._row_label(hw)

    async def check_filters():
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(screen)
            status = screen.query_one("#history_status", Select)
            status.value = "searching"
            await pilot.pause()
            assert screen._filtered == [searching, preparation_only]
            status.value = "inferring"
            await pilot.pause()
            assert screen._filtered == [inferring]
            status.value = "in_progress"
            await pilot.pause()
            assert screen._filtered == [hw]
            screen._render_result(hw, "in_progress")
            assert tr("In progress") in str(screen.query_one("#result", Static).content)

    asyncio.run(check_filters())


@pytest.mark.parametrize("record_after_query", ["partial", "missing", "different_id"])
def test_history_sync_never_submits_or_loses_the_queried_id(tmp_path, monkeypatch, record_after_query):
    from af3_tui.backend import dsub

    screen = HistoryScreen(JobSpec(jobs_root=str(tmp_path)))
    job_dir = screen.store.create_job_dir(JobSpec())
    original = {"job_id": job_dir.name, "status": "running", "dsub_job_id": "1234"}
    screen.store.write_meta(job_dir, original)
    calls = []

    def run(command, **kwargs):
        assert command == [screen.submitter.djob_bin, "-J", "1234"]
        calls.append(command)
        if len(calls) == 1:
            if record_after_query == "missing":
                (job_dir / "meta.json").unlink()
            else:
                partial = {"job_id": job_dir.name, "status": "running", "name": "keep-me"}
                if record_after_query == "different_id":
                    partial["dsub_job_id"] = "5678"
                screen.store.write_meta(job_dir, partial)
        return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
            "data": {"successData": [{"state": "SUCCEEDED"}]},
        }))

    monkeypatch.setattr(dsub.subprocess, "run", run)
    if record_after_query == "missing":
        with pytest.raises(FileNotFoundError):
            screen._sync_status_from_donau(original)
        assert not (job_dir / "meta.json").exists()
    elif record_after_query == "different_id":
        with pytest.raises(ValueError, match="Donau job ID changed"):
            screen._sync_status_from_donau(original)
        assert screen.store.read_meta(job_dir)["dsub_job_id"] == "5678"
    else:
        screen._sync_status_from_donau(original)
        repaired = screen.store.read_meta(job_dir)
        assert repaired["dsub_job_id"] == "1234"
        assert repaired["status"] == "completed"
        assert repaired["name"] == "keep-me"
        screen._sync_status_from_donau(repaired)
        assert screen.store.read_meta(job_dir) == repaired
    assert len(calls) == (2 if record_after_query == "partial" else 1)


@pytest.mark.parametrize("existing_state", ["running", "completed"])
@pytest.mark.parametrize("ambiguous", [False, True])
def test_history_recovers_name_id_and_log_from_bh_receipt(tmp_path, monkeypatch, ambiguous, existing_state):
    from af3_tui.backend import dsub

    screen = HistoryScreen(JobSpec(jobs_root=str(tmp_path / "tui-jobs")))
    job_dir = screen.store.create_job_dir(JobSpec(name="case-A"))
    input_dir = job_dir / "input"
    (input_dir / "case-A.json").write_text("{}")
    if existing_state == "completed":
        screen.store.update_status(job_dir, "completed", dsub_job_id="1234",
                                   extra={"donau_state": "SUCCEEDED", "name": "case-A"})
    else:
        screen.store.update_status(job_dir, "running", extra={"donau_state": "PENDING"})
    assert screen._stdout_path(screen.store.read_meta(job_dir)) is None
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    root = tmp_path / "jobs" / "lx-run"

    def receipt(job_id, key, directory):
        request = root / ("request-" + key * 32)
        request.mkdir(parents=True)
        config = f'input_name = "case-A"\n[paths]\ninput = {json.dumps(str(directory))}\n'
        args = shlex.quote(json.dumps({"config": config}))
        (request / "metadata.json").write_text(json.dumps({
            "job_id": job_id, "script": f"exec python3 -m scripts.cli.lx execute <<< {args}\n",
        }))
        (request / "submission.json").write_text(json.dumps({
            "data": {"jobId": job_id}, "code": "success",
        }))
        (request / "stdout.log").write_text(f"Launcher log for {job_id}\n")

    receipt("1234", "a", input_dir)
    receipt("5678", "b", input_dir.with_name("other-input"))
    if ambiguous:
        receipt("4321", "c", input_dir)
    calls = []

    def run(command, **kwargs):
        assert command == [screen.submitter.djob_bin, "-J", "1234"]
        calls.append(command)
        return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
            "data": {"successData": [{"state": "SUCCEEDED"}]},
        }))

    monkeypatch.setattr(dsub.subprocess, "run", run)
    app = SimpleNamespace(call_from_thread=lambda *args: None)
    monkeypatch.setattr(HistoryScreen, "app", property(lambda self: app))
    from af3_tui.screens import history

    scans = []
    recover = history.recover_bh_receipts

    def track_recover(dirs, root):
        scans.append(root)
        return recover(dirs, root)

    monkeypatch.setattr(history, "recover_bh_receipts", track_recover)
    screen._query_and_sync_donau_statuses()
    assert not scans
    assert not calls
    assert "bh_log_dir" not in screen.store.read_meta(job_dir)
    screen._query_and_sync_donau_statuses(recover=True)
    screen._query_and_sync_donau_statuses()
    assert scans == [root]
    meta = screen.store.read_meta(job_dir)
    if ambiguous:
        assert not calls
        assert "bh_log_dir" not in meta
    else:
        assert len(calls) == 1
        assert meta["dsub_job_id"] == "1234"
        assert meta["status"] == "completed"
        assert screen._row_label(meta).startswith("case-A 1234 ")
        assert screen._stdout_path(meta) == root / ("request-" + "a" * 32) / "stdout.log"
        assert "Launcher log for 1234" in screen._log_text(meta, "completed")
        assert screen._stdout_path({**meta, "bh_log_dir": str(tmp_path)}) is None
