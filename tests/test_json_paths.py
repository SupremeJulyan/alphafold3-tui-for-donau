"""JSON import paths follow the same home expansion as path completion."""
import json
from pathlib import Path

import pytest

from af3_tui.backend.json_builder import import_any_json, load_jobs_json


@pytest.mark.parametrize("loader", [import_any_json, load_jobs_json])
@pytest.mark.parametrize("form", ["home", "absolute", "relative"])
def test_json_import_expands_home_and_resolves_referenced_paths(tmp_path, monkeypatch, loader, form):
    monkeypatch.setenv("HOME", str(tmp_path))
    directory = tmp_path / "input with spaces"
    directory.mkdir()
    (directory / "template.cif").write_text("data_template\n")
    data = {
        "dialect": "alphafold3", "version": 2, "name": "path test",
        "modelSeeds": [1],
        "sequences": [{"protein": {
            "id": "A", "sequence": "ACDE", "unpairedMsaPath": "query.a3m",
            "templates": [{"mmcifPath": "template.cif",
                           "queryIndices": [0], "templateIndices": [0]}],
        }}],
    }
    source = directory / "input.json"
    source.write_text(json.dumps(data))
    monkeypatch.chdir(tmp_path)
    path = {
        "home": Path("~/input with spaces/input.json"),
        "absolute": source,
        "relative": Path("input with spaces/input.json"),
    }[form]
    result = loader(path)
    job = result[0].job if isinstance(result, list) else result
    assert job is not None
    assert job.entities[0].unpaired_msa_path == str(directory / "query.a3m")
    assert job.entities[0].templates[0].mmcif == "data_template\n"


@pytest.mark.parametrize("loader", [import_any_json, load_jobs_json])
def test_missing_json_path_reports_expanded_location(tmp_path, monkeypatch, loader):
    monkeypatch.setenv("HOME", str(tmp_path))
    with pytest.raises(FileNotFoundError) as error:
        loader(Path("~/missing.json"))
    assert error.value.filename == str(tmp_path / "missing.json")
