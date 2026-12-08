"""CLI output paths must survive materialization and BH preparation."""
import json
from pathlib import Path
from shlex import quote

import pytest

from af3_tui import cli
from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.store import JobStore


@pytest.mark.parametrize("version", ["hw", "bh"])
@pytest.mark.parametrize("custom", [False, True])
def test_submit_output_directory(tmp_path, monkeypatch, capsys, version, custom):
    source = tmp_path / "input.json"
    source.write_text(json.dumps({
        "dialect": "alphafold3", "version": 1, "name": "output_test",
        "modelSeeds": [1],
        "sequences": [{"protein": {"id": "A", "sequence": "ACDE"}}],
    }))
    store = JobStore(tmp_path / "jobs")
    monkeypatch.setattr(cli, "DsubSubmitter", lambda: DsubSubmitter(store=store))
    monkeypatch.chdir(tmp_path)
    args = ["submit", "--json", str(source), "--queue", "test_queue",
            "--version", version, "--dry-run"]
    if custom:
        args += ["--output", "results with spaces/nested"]
    assert cli.main(args) == 0
    output = capsys.readouterr().out
    job_dir = Path(next(line.removeprefix("job_dir: ") for line in output.splitlines()
                        if line.startswith("job_dir: ")))
    meta = store.read_meta(job_dir)
    expected = tmp_path / "results with spaces/nested" if custom else job_dir / "output"
    assert Path(meta["paths"]["output"]) == expected
    assert expected.is_dir()
    assert meta["spec"]["output_dir"] == (str(expected) if custom else None)
    script = (job_dir / "job_run.sh").read_text()
    assert quote(str(expected) if custom else "./output") in script
    if version == "bh":
        preparation = [store.read_meta(path) for path in store.root.iterdir()
                       if path != job_dir]
        assert len(preparation) == 1
        assert preparation[0]["hidden_from_history"]
        assert preparation[0]["spec"]["output_dir"] is None
        assert Path(preparation[0]["paths"]["output"]).parent != expected
