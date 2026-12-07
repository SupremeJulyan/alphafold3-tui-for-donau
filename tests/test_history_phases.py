import asyncio
from types import SimpleNamespace

import pytest
from textual.app import App
from textual.widgets import Select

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


def test_combined_job_changes_phase_when_prepared_input_appears(tmp_path, monkeypatch):
    spec = JobSpec(
        name="combined",
        jobs_root=str(tmp_path),
        entities=[EntitySpec(sequence="AC", entity_type=EntityType.PROTEIN)],
    )
    screen = HistoryScreen(spec)
    job_dir = screen.store.materialize(spec)
    meta = screen.store.update_status(job_dir, "running", extra={"name": "renamed"})
    # Exercise metadata written before the search flag was added too.
    meta.pop("search_required")
    screen.store.write_meta(job_dir, meta)
    screen._history_snapshot = screen._history_jobs()
    assert screen._history_snapshot[0]["phase"] == "searching"

    (job_dir / "local_af3_tmp" / "combined.json").write_text("{}")
    refreshes = []
    app = SimpleNamespace(call_from_thread=lambda callback, *args: refreshes.append(args))
    monkeypatch.setattr(HistoryScreen, "app", property(lambda self: app))
    screen._query_and_sync_donau_statuses()

    assert refreshes == [(True, [])]
    assert screen._history_jobs()[0]["phase"] == "inferring"


def test_stage_filters_and_row_labels(tmp_path, monkeypatch):
    spec = JobSpec(af3_version="bh", jobs_root=str(tmp_path))
    screen = HistoryScreen(spec)
    searching = {
        "job_id": "bh-search", "status": "running", "spec": {"af3_version": "bh"},
        "preparation_dsub_job_id": "1001",
    }
    inferring = {**searching, "job_id": "bh-inference", "dsub_job_id": "1002"}
    preparation_only = {
        "job_id": "prepare-only", "status": "running", "spec": {"run_inference": False},
    }
    screen._history_snapshot = [searching, inferring, preparation_only]
    monkeypatch.setattr(screen, "action_refresh", lambda: None)
    monkeypatch.setattr(screen, "_sync_donau_statuses", lambda: None)

    assert tr("Searching") in screen._row_label(searching)
    assert tr("Searching") in screen._row_label(preparation_only)
    assert tr("Running inference") in screen._row_label(inferring)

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

    asyncio.run(check_filters())
