"""Backend unit tests (no dsub required)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.flags import FlagRegistry
from af3_tui.backend.json_builder import (
    build_af3_dict,
    import_any_json,
    import_server_job,
    parse_fasta,
)
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec, chain_ids
from af3_tui.backend.script import render_job_run_sh
from af3_tui.backend.store import JobStore
from af3_tui.state import new_job_spec


def test_chain_ids():
    assert chain_ids(3) == ["A", "B", "C"]
    assert chain_ids(27)[26] == "AA"


def test_build_protein_json():
    job = JobSpec(
        name="t",
        entities=[
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE", copies=2)
        ],
        model_seeds=[1],
    )
    data = build_af3_dict(job)
    assert data["dialect"] == "alphafold3"
    assert data["sequences"][0]["protein"]["id"] == ["A", "B"]
    assert "unpairedMsa" not in data["sequences"][0]["protein"]


def test_ligand_and_ion():
    job = JobSpec(
        name="lig",
        entities=[
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="AAAA", copies=1),
            EntitySpec(entity_type=EntityType.LIGAND, ccd_code="ATP", copies=1),
            EntitySpec(entity_type=EntityType.ION, ccd_code="MG", copies=2),
        ],
        model_seeds=[7],
    )
    data = build_af3_dict(job)
    assert data["sequences"][1]["ligand"]["ccdCodes"] == ["ATP"]
    assert data["sequences"][2]["ligand"]["ccdCodes"] == ["MG"]
    assert data["sequences"][2]["ligand"]["id"] == ["C", "D"]


def test_ccd_code_builds_ligand_json():
    job = JobSpec(
        name="ccd",
        entities=[EntitySpec(entity_type=EntityType.CCD_CODE, ccd_code="ATP")],
        model_seeds=[1],
    )
    data = build_af3_dict(job)
    assert data["sequences"][0]["ligand"]["ccdCodes"] == ["ATP"]

def test_msa_disables_pipeline():
    job = JobSpec(
        name="m",
        entities=[
            EntitySpec(
                entity_type=EntityType.PROTEIN,
                sequence="ACDE",
                unpaired_msa=">query\nACDE\n",
            )
        ],
        run_data_pipeline=True,
        model_seeds=[1],
    )
    assert job.run_data_pipeline is False


def test_server_import():
    server = [
        {
            "name": "srv",
            "modelSeeds": ["42"],
            "sequences": [
                {"proteinChain": {"sequence": "ACDE", "count": 1}},
                {"ligand": {"ligand": "CCD_ATP", "count": 1}},
                {"ion": {"ion": "MG", "count": 1}},
            ],
            "dialect": "alphafoldserver",
            "version": 1,
        }
    ]
    job = import_server_job(server)
    assert job.name == "srv"
    assert job.model_seeds == [42]
    assert len(job.entities) == 3
    data = build_af3_dict(job)
    assert data["sequences"][0]["protein"]["sequence"] == "ACDE"


def test_parse_fasta():
    text = ">a\nACDE\n>b\nGGGG\n"
    assert parse_fasta(text) == [("a", "ACDE"), ("b", "GGGG")]


def test_flag_registry_argv():
    reg = FlagRegistry.from_config()
    values = reg.resolve(
        json_path="./input/a.json",
        output_dir="./output",
        model_dir="/models",
        run_data_pipeline=True,
        run_inference=True,
        overrides={"cpu_device": "localhost:0"},
    )
    argv = reg.to_argv(values)
    assert "--json_path=./input/a.json" in argv
    assert "--run_data_pipeline" in argv
    assert "--cpu_device=localhost:0" in argv


def test_render_script_contains_dsub_and_flags():
    job = new_job_spec()
    job.entities.append(
        EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE", copies=1)
    )
    job.model_seeds = [1]
    script = render_job_run_sh(job)
    assert "#DSUB -q" in script
    assert "module load" in script
    assert "--json_path=" in script
    assert "run_alphafold" in script


def test_dsub_submitter_uses_script_mode(tmp_path: Path, monkeypatch):
    captured = {}

    def fake_run(args, **kwargs):
        captured["args"] = args
        captured["cwd"] = kwargs["cwd"]
        return SimpleNamespace(
            returncode=0, stdout="Submit job <54321> successfully.", stderr=""
        )

    monkeypatch.setattr(
        "af3_tui.backend.dsub.shutil.which", lambda _: "/usr/bin/dsub"
    )
    monkeypatch.setattr("af3_tui.backend.dsub.subprocess.run", fake_run)

    store = JobStore(root=tmp_path)
    submitter = DsubSubmitter(store=store)
    spec = JobSpec(
        name="submit",
        entities=[
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE", copies=1)
        ],
        model_seeds=[1],
    )

    result = submitter.submit(spec)

    assert result.ok
    assert captured["args"] == [
        submitter.dsub_bin,
        "--script",
        "job_run.sh",
    ]
    assert captured["cwd"] == str(result.job_dir)
    meta = store.read_meta(result.job_dir)
    assert meta["status"] == "submitted"
    assert meta["dsub_job_id"] == "54321"


def test_dsub_status_query_and_mapping(tmp_path: Path, monkeypatch):
    captured = {}

    def fake_run(args, **kwargs):
        captured["args"] = args
        return SimpleNamespace(
            returncode=0,
            stdout=json.dumps(
                {"data": {"successData": [{"jobId": "54321", "state": "RUNNING"}]}, "errorData": {}}
            ),
            stderr="",
        )

    monkeypatch.setattr("af3_tui.backend.dsub.subprocess.run", fake_run)
    submitter = DsubSubmitter(store=JobStore(root=tmp_path))

    assert submitter.query_status("54321") == "RUNNING"
    assert submitter.local_status("RUNNING") == "running"
    assert submitter.local_status("SUCCEEDED") == "completed"
    assert submitter.local_status("FAILED") == "failed"
    assert captured["args"] == [submitter.djob_bin, "-J", "54321"]


def test_store_dry_materialize(tmp_path: Path):
    store = JobStore(root=tmp_path)
    job = new_job_spec()
    job.name = "unit"
    job.entities.append(
        EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE", copies=1)
    )
    job.model_seeds = [1]
    job_dir = store.materialize(job)
    assert (job_dir / "input" / "unit.json").is_file()
    assert (job_dir / "job_run.sh").is_file()
    assert (job_dir / "meta.json").is_file()
    meta = store.read_meta(job_dir)
    assert meta["status"] == "prepared"
    data = json.loads((job_dir / "input" / "unit.json").read_text())
    assert data["name"] == "unit"


def test_dsub_status_query_rejects_bad_job_id(tmp_path: Path):
    submitter = DsubSubmitter(store=JobStore(root=tmp_path))
    with pytest.raises(ValueError, match="Invalid Donau job ID"):
        submitter.query_status("123; rm -rf /")


def test_store_saved_draft(tmp_path: Path):
    store = JobStore(root=tmp_path)
    job = JobSpec(
        name="draft",
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
        model_seeds=[1],
    )
    draft_dir = store.save_draft(job)
    meta = store.read_meta(draft_dir)
    assert meta["status"] == "saved_draft"
    assert meta["spec"]["name"] == "draft"
    assert store.list_jobs() == [meta]
    assert not (draft_dir / "job_run.sh").exists()

def test_store_rename_and_delete_job(tmp_path: Path):
    store = JobStore(root=tmp_path)
    job = JobSpec(name="before", entities=[], model_seeds=[1])
    job_dir = store.save_draft(job)

    renamed = store.rename_job(job_dir.name, "after job")
    assert renamed["name"] == "after_job"
    assert renamed["spec"]["name"] == "after_job"

    store.delete_job(job_dir.name)
    assert store.list_jobs() == []

def test_import_af3_file(tmp_path: Path):
    p = tmp_path / "in.json"
    p.write_text(
        json.dumps(
            {
                "name": "x",
                "modelSeeds": [1],
                "sequences": [
                    {"protein": {"id": "A", "sequence": "ACDE"}},
                    {"ligand": {"id": "B", "smiles": "CCO"}},
                ],
                "dialect": "alphafold3",
                "version": 1,
            }
        ),
        encoding="utf-8",
    )
    job = import_any_json(p)
    assert job.entities[1].smiles == "CCO"
