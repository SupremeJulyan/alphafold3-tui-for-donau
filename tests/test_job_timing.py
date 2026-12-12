import re
import os
import subprocess
from types import SimpleNamespace

import pytest

from af3_tui.backend import script
from af3_tui.backend.timing import TIMING_LINE, format_timing
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.screens.history import HistoryScreen


@pytest.mark.parametrize(
    ("search_exit", "inference_exit"),
    [(0, 0), (7, 0), (0, 8), (None, 0), (0, None)],
)
def test_hw_job_prints_one_timing_summary(tmp_path, monkeypatch, search_exit, inference_exit):
    search_ran = search_exit is not None
    inference_ran = inference_exit is not None and search_exit in (None, 0)
    exit_code = search_exit or inference_exit or 0
    prefix = tmp_path / "fake python"
    (prefix / "bin").mkdir(parents=True)
    search = prefix / "bin" / "python"
    search.write_text(f"#!/bin/bash\nprintf 'search stub\\n'\nexit {search_exit or 0}\n")
    search.chmod(0o755)
    inference = tmp_path / "fake inference"
    inference.write_text(f"#!/bin/bash\nprintf 'inference stub\\n'\nexit {inference_exit or 0}\n")
    inference.chmod(0o755)
    entity = EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")
    if not search_ran:
        entity.unpaired_msa = entity.paired_msa = ""
        entity.templates = []
    spec = JobSpec(entities=[entity], run_inference=inference_exit is not None)
    rendered = script.render_job_run_sh(spec)
    rendered, count = re.subn(r'run_stage inference "[^"]+/resources/bin/run_alphafold"',
                              f'run_stage inference "{inference}"', rendered)
    assert count == 1
    assert "{{" not in rendered
    # Run the real rendered shell control flow, replacing only external cluster programs.
    proc = subprocess.run(
        ["bash", "-c", "module() { :; }\n" + rendered],
        cwd=tmp_path, capture_output=True, text=True, timeout=5,
        env={**os.environ, "AF3_PYTHON_PREFIX": str(prefix), "AF3_TUI_ROOT": str(tmp_path)},
    )
    assert ("search stub" in proc.stdout) is search_ran
    assert ("inference stub" in proc.stdout) is inference_ran
    assert proc.returncode == exit_code, proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.startswith("AF3 timing:")]
    assert len(lines) == 1, proc.stdout
    assert TIMING_LINE.fullmatch(lines[0])
    fields = dict(field.split("=") for field in lines[0].split()[2:])
    assert int(fields["total"][:-1]) == sum(
        int(fields[stage][:-1]) for stage in ("search", "inference") if fields[stage] != "-"
    )
    outcome = "success" if not exit_code else "failed"
    search = r"\d+s" if search_ran else "-"
    inference = r"\d+s" if inference_ran else "-"
    assert re.fullmatch(rf"AF3 timing: search={search} inference={inference} total=\d+s status={outcome}", lines[0])
    assert not any(line.startswith("real ") for line in proc.stdout.splitlines())


def test_history_reads_new_and_legacy_timing():
    meta = {"status": "completed", "job_wallclock_duration": 100}
    assert HistoryScreen._elapsed_seconds(
        HistoryScreen, meta, "AF3 timing: search=12s inference=44s total=57s status=success"
    ) == 57
    assert HistoryScreen._elapsed_seconds(HistoryScreen, meta, "real 57.01") == 57


def test_bh_summary_is_shown_with_inference_log():
    summary = format_timing(
        {"wallclock_duration": 12},
        {"start_time": "2026-12-07T12:00:00Z", "end_time": "2026-12-07T12:00:45Z"},
        succeeded=True,
    )
    assert summary == "AF3 timing: search=12s inference=45s total=57s status=success"
    assert TIMING_LINE.fullmatch(summary)
    meta = {"status": "completed", "job_wallclock_duration": 45, "timing_summary": summary}
    screen = SimpleNamespace(_scheduler_log_text=lambda meta, category: "inference output\n")
    assert HistoryScreen._log_text(screen, meta, "completed") == f"inference output\n{summary}"
    assert HistoryScreen._elapsed_seconds(HistoryScreen, meta) == 57


def test_missing_bh_stage_duration_does_not_report_a_partial_total():
    summary = format_timing({"wallclock_duration": 12}, {}, succeeded=False)
    assert summary == "AF3 timing: search=12s inference=- total=- status=failed"
    assert TIMING_LINE.fullmatch(summary)
