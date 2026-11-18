"""Backend unit tests (no dsub required)."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from af3_tui.backend.config import load_defaults, reload_config, save_user_settings
from af3_tui.backend.ccd import ccd_name, ccd_version
from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.flags import FlagRegistry
from af3_tui.backend.json_builder import (
    MAX_BULK_JOBS,
    build_af3_dict,
    import_any_json,
    import_server_job,
    load_jobs_json,
    parse_fasta,
)
from af3_tui.backend.models import (
    COPIES_LIMITS,
    EntitySpec,
    EntityType,
    JobSpec,
    chain_ids,
    copies_error,
    sequence_error,
)
from af3_tui.backend.script import build_cli_args, render_job_run_sh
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
        model_seeds=[1],
    )
    assert job.effective_run_data_pipeline is False


def test_empty_custom_msa_fields_disable_pipeline():
    job = JobSpec(
        entities=[
            EntitySpec(
                entity_type=EntityType.PROTEIN,
                sequence="ACDE",
                unpaired_msa="",
                paired_msa="",
            )
        ]
    )
    assert job.effective_run_data_pipeline is False
    protein = build_af3_dict(job)["sequences"][0]["protein"]
    assert protein["unpairedMsa"] == ""
    assert protein["pairedMsa"] == ""


def test_ptm_and_template_import_export_round_trip(tmp_path):
    template_path = tmp_path / "template.cif"
    job = JobSpec(
        entities=[
            EntitySpec(
                entity_type=EntityType.PROTEIN,
                sequence="ACDE",
                modifications=[{"ptm_type": "SEP", "ptm_position": 2}],
                templates=[
                    {
                        "mmcif_path": str(template_path),
                        "query_indices": [0, 2],
                        "template_indices": [3, 5],
                    }
                ],
            )
        ],
        model_seeds=[1],
    )
    data = build_af3_dict(job)
    assert data["version"] == 2
    protein = data["sequences"][0]["protein"]
    assert protein["modifications"] == [{"ptmType": "SEP", "ptmPosition": 2}]
    assert protein["templates"][0]["mmcifPath"] == str(template_path)

    input_path = tmp_path / "input.json"
    input_path.write_text(json.dumps(data), encoding="utf-8")
    imported = import_any_json(input_path)
    assert imported.entities[0].modifications[0].ptm_type == "SEP"
    assert imported.entities[0].templates[0].mmcif_path == str(template_path)
    assert imported.entities[0].templates[0].query_indices == [0, 2]

    imported.entities[0].templates = []
    assert build_af3_dict(imported)["sequences"][0]["protein"]["templates"] == []


def test_nucleic_acid_modifications_round_trip(tmp_path):
    job = JobSpec(
        entities=[
            EntitySpec(
                entity_type=EntityType.DNA,
                sequence="AGATCG",
                modifications=[{"modification_type": "5CM", "base_position": 2}],
            ),
            EntitySpec(
                entity_type=EntityType.RNA,
                sequence="AGCU",
                modifications=[{"modification_type": "2MG", "base_position": 1}],
            ),
        ],
        model_seeds=[1],
    )
    data = build_af3_dict(job)
    assert data["sequences"][0]["dna"]["modifications"] == [
        {"modificationType": "5CM", "basePosition": 2}
    ]
    assert data["sequences"][1]["rna"]["modifications"] == [
        {"modificationType": "2MG", "basePosition": 1}
    ]

    input_path = tmp_path / "nucleic-acids.json"
    input_path.write_text(json.dumps(data), encoding="utf-8")
    imported = import_any_json(input_path)
    assert imported.entities[0].modifications[0].base_position == 2
    assert imported.entities[1].modifications[0].modification_type == "2MG"

    server_job = import_server_job(
        {
            "sequences": [
                {
                    "dnaSequence": {
                        "sequence": "ACGT",
                        "modifications": [{"modificationType": "5CM", "basePosition": 3}],
                    }
                },
                {
                    "rnaSequence": {
                        "sequence": "AGCU",
                        "modifications": [{"modificationType": "2MG", "basePosition": 1}],
                    }
                },
            ]
        }
    )
    assert server_job.entities[0].modifications[0].base_position == 3
    assert server_job.entities[1].modifications[0].modification_type == "2MG"


def test_nucleic_acid_modification_positions_must_fit_sequence():
    with pytest.raises(ValueError, match="within the sequence"):
        EntitySpec(
            entity_type=EntityType.DNA,
            sequence="ACGT",
            modifications=[{"modification_type": "5CM", "base_position": 5}],
        )


def test_pipeline_default_is_inferred_from_entities():
    assert JobSpec().effective_run_data_pipeline is False
    assert JobSpec(
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")]
    ).effective_run_data_pipeline is True
    assert JobSpec(
        entities=[EntitySpec(entity_type=EntityType.DNA, sequence="ACGT")]
    ).effective_run_data_pipeline is True
    assert JobSpec(
        entities=[EntitySpec(entity_type=EntityType.LIGAND, ccd_code="ATP")]
    ).effective_run_data_pipeline is False


def test_pipeline_manual_override_and_stale_flag_override():
    job = JobSpec(
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
        run_data_pipeline=False,
        flag_overrides={"run_data_pipeline": True},
    )
    args = build_cli_args(
        job, json_path="input.json", output_dir="output", model_dir="models"
    )
    assert job.effective_run_data_pipeline is False
    assert "--norun_data_pipeline" in args
    assert "--run_data_pipeline" not in args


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
    assert "--run_data_pipeline" in script


def test_ligand_only_job_skips_data_pipeline():
    job = new_job_spec()
    job.entities.append(EntitySpec(entity_type=EntityType.LIGAND, ccd_code="ATP"))
    script = render_job_run_sh(job)
    assert "--norun_data_pipeline" in script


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
                {
                    "data": {
                        "successData": [
                            {
                                "jobId": "54321",
                                "state": "RUNNING",
                                "startTime": "2026-03-20T10:00:00Z",
                                "endTime": None,
                                "jobWallclockDuration": 242,
                            }
                        ]
                    },
                    "errorData": {},
                }
            ),
            stderr="",
        )

    monkeypatch.setattr("af3_tui.backend.dsub.subprocess.run", fake_run)
    submitter = DsubSubmitter(store=JobStore(root=tmp_path))

    assert submitter.query_status("54321") == "RUNNING"
    info = submitter.query_job_info("54321")
    assert info == {
        "state": "RUNNING",
        "start_time": "2026-03-20T10:00:00Z",
        "end_time": None,
        "wallclock_duration": 242,
    }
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


def test_advanced_settings_are_persisted(tmp_path: Path, monkeypatch):
    settings_path = tmp_path / "settings.yaml"
    monkeypatch.setattr(
        "af3_tui.backend.config.user_settings_path", lambda: settings_path
    )

    try:
        save_user_settings(
            {
                "model_dir": str(tmp_path / "models"),
                "run_inference": False,
                "flags": {"pdb_database_path": str(tmp_path / "pdb")},
            }
        )
        defaults = load_defaults()
        assert defaults["model_dir"] == str(tmp_path / "models")
        assert defaults["run_inference"] is False
        assert defaults["flags"]["pdb_database_path"] == str(tmp_path / "pdb")
        assert "jobs_root" not in defaults
    finally:
        reload_config()


def test_job_store_defaults_to_user_home(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("HOME", str(tmp_path))
    store = JobStore()

    assert store.root == tmp_path / ".af3_tui" / "jobs"


def test_submitter_uses_job_specific_jobs_root(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path))
    jobs_root = tmp_path / "custom_jobs"
    spec = JobSpec(
        name="custom-root",
        jobs_root=str(jobs_root),
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
        model_seeds=[1],
    )

    result = DsubSubmitter().submit(spec, dry_run=True)

    assert result.ok
    assert result.job_dir.parent == jobs_root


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


def test_copies_limits_match_server_frontend():
    assert COPIES_LIMITS[EntityType.PROTEIN] == 1000
    assert COPIES_LIMITS[EntityType.DNA] == 1000
    assert COPIES_LIMITS[EntityType.RNA] == 1000
    assert COPIES_LIMITS[EntityType.CCD_CODE] == 1000
    assert COPIES_LIMITS[EntityType.LIGAND] == 50
    assert COPIES_LIMITS[EntityType.ION] == 50

    assert copies_error(1, EntityType.PROTEIN) is None
    assert copies_error(1000, EntityType.PROTEIN) is None
    assert copies_error(1001, EntityType.PROTEIN) == "Exceeds 1000"
    assert copies_error(50, EntityType.LIGAND) is None
    assert copies_error(51, EntityType.LIGAND) == "Exceeds 50"
    assert copies_error(51, EntityType.ION) == "Exceeds 50"
    assert copies_error(0, EntityType.PROTEIN) == "Below 1"


def test_sequence_error_matches_server_wording():
    assert sequence_error(EntityType.PROTEIN, "ACDE") is None
    assert "B, J, O, U, X, Z" in sequence_error(EntityType.PROTEIN, "ACDB")
    assert sequence_error(EntityType.PROTEIN, "ACD") == "Entry under 4 amino acids"
    assert sequence_error(EntityType.DNA, "ACGT") is None
    assert "A, C, G, T" in sequence_error(EntityType.DNA, "ACGU")
    assert sequence_error(EntityType.RNA, "ACGU") is None
    assert "A, C, G, U" in sequence_error(EntityType.RNA, "ACGT")
    assert sequence_error(EntityType.LIGAND, "") is None


def test_ccd_name_lookup_and_version():
    assert ccd_version() == "2026_07_28"
    assert ccd_name("ATP") == "ADENOSINE-5'-TRIPHOSPHATE"
    assert ccd_name("atp") == "ADENOSINE-5'-TRIPHOSPHATE"
    assert ccd_name("ZZZ") is None


def test_load_jobs_json_validates_each_job(tmp_path: Path):
    path = tmp_path / "bulk.json"
    path.write_text(
        json.dumps(
            {
                "jobs": [
                    {
                        "sequences": [{"protein": {"id": "A", "sequence": "ACDE"}}],
                    },
                    {
                        "name": "short",
                        "sequences": [{"protein": {"id": "A", "sequence": "ACD"}}],
                    },
                    {
                        "name": "ligand",
                        "sequences": [
                            {"ligand": {"id": "B", "ccdCodes": ["ATP"]}}
                        ],
                    },
                ]
            }
        ),
        encoding="utf-8",
    )
    entries = load_jobs_json(path)
    assert len(entries) == 3
    assert entries[0].ok and entries[0].job.name == "imported_job_1"
    assert not entries[1].ok
    assert entries[1].error == "Entry under 4 amino acids"
    assert entries[2].ok and entries[2].job.name == "ligand"


def test_load_jobs_json_rejects_more_than_100_jobs(tmp_path: Path):
    path = tmp_path / "too-many.json"
    item = {"sequences": [{"protein": {"id": "A", "sequence": "ACDE"}}]}
    path.write_text(
        json.dumps({"jobs": [item] * (MAX_BULK_JOBS + 1)}), encoding="utf-8"
    )
    with pytest.raises(ValueError, match="maximum 100"):
        load_jobs_json(path)


def test_remaining_jobs_ignores_drafts_and_counts_submitted(tmp_path: Path):
    store = JobStore(root=tmp_path)
    draft = store.save_draft(
        JobSpec(name="draft", entities=[], model_seeds=[1])
    )
    assert store.submitted_today() == 0
    assert store.remaining_jobs() is None
    assert store.remaining_jobs(daily_limit=30) == 30

    store.update_status(draft, "submitted", dsub_job_id="54321")
    assert store.submitted_today() == 1
    assert store.remaining_jobs() is None
    assert store.remaining_jobs(daily_limit=30) == 29
