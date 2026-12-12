import os
from pathlib import Path
import subprocess

import pytest


@pytest.mark.parametrize("version", ["hw", "bh"])
@pytest.mark.parametrize("failure", ["", "search", "inference"])
def test_stage_timing(tmp_path, version, failure):
    from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
    from af3_tui.backend.script import render_job_run_sh

    spec = JobSpec(af3_version=version, entities=[
        EntitySpec(entity_type=EntityType.PROTEIN, sequence="AC")
    ])
    script = render_job_run_sh(spec)
    assert "{{" not in script
    assert "--cpus 576" in script and "--shards-db-dir" in script
    script = script.replace('source "$AF3_RELEASE/runtime/runtime-environment.sh"', ':')
    script = script.replace('    "$@"', """
    echo "stage=$active_stage $*"
    SECONDS=$((SECONDS + 2))
    if [[ $active_stage == "$FAIL_STAGE" ]]; then return 17; fi""")
    result = subprocess.run(
        ["bash"], input="module() { :; }\n" + script, cwd=tmp_path, text=True,
        capture_output=True, env=dict(os.environ, FAIL_STAGE=failure, CCS_JOB_ID="1",
            CCS_ALLOC_FILE="/dev/null", CCS_TASK_REPLICA="1", AF3_TUI_ROOT="/mock",
            AF3_PYTHON_PREFIX="/mock/env"),
    )
    assert result.returncode == (17 if failure else 0), result
    assert "stage=search" in result.stdout
    assert ("stage=inference" in result.stdout) == (failure != "search")
    summary, = [line for line in result.stdout.splitlines() if line.startswith("AF3 timing:")]
    values = dict(item.split("=") for item in summary.split()[2:])
    assert values["status"] == ("failed" if failure else "success")
    search = int(values["search"][:-1])
    assert search >= 2
    if failure == "search":
        assert values["inference"] == "-"
        inference = 0
    else:
        inference = int(values["inference"][:-1])
        assert inference >= 2
    assert values["total"] == f"{search + inference}s"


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
