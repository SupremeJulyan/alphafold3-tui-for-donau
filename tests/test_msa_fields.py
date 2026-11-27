import json

from af3_tui.backend import dsub
from af3_tui.backend.json_builder import build_af3_dict, import_any_json, load_jobs_json
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.script import render_job_run_sh
from af3_tui.backend.store import JobStore


def test_import_preserves_protein_and_rna_msa_paths(tmp_path):
    source = tmp_path / "input.json"
    source.write_text(json.dumps({
        "name": "msa-paths",
        "modelSeeds": [1],
        "dialect": "alphafold3",
        "version": 2,
        "sequences": [
            {"protein": {"id": "A", "sequence": "ACDE", "templates": [],
                         "unpairedMsaPath": "protein.a3m", "pairedMsa": ""}},
            {"rna": {"id": "B", "sequence": "ACGU", "unpairedMsaPath": "rna.a3m"}},
            {"rna": {"id": "C", "sequence": "ACGU", "unpairedMsa": ""}},
        ],
    }))
    bulk = load_jobs_json(source)[0]
    assert bulk.job is not None, bulk.error
    for spec in (import_any_json(source), bulk.job):
        assert not spec.inferred_run_data_pipeline
        assert not spec.can_use_sharded_search
        protein, rna_path, rna_inline = build_af3_dict(spec)["sequences"]
        assert protein["protein"]["unpairedMsaPath"] == str(tmp_path / "protein.a3m")
        assert protein["protein"]["pairedMsa"] == ""
        assert rna_path["rna"]["unpairedMsaPath"] == str(tmp_path / "rna.a3m")
        assert rna_inline["rna"]["unpairedMsa"] == ""


def test_serialization_prefers_inline_msa_kept_by_the_editor():
    entity = EntitySpec(
        entity_type=EntityType.PROTEIN, sequence="AC",
        unpaired_msa=">query\nAC\n", unpaired_msa_path="uploaded.a3m",
        paired_msa="", templates=[],
    )
    protein = build_af3_dict(JobSpec(entities=[entity]))["sequences"][0]["protein"]
    assert protein["unpairedMsa"] == entity.unpaired_msa
    assert "unpairedMsaPath" not in protein


def test_submission_rejects_partial_protein_msa_before_creating_job(tmp_path):
    entity = EntitySpec(entity_type=EntityType.PROTEIN, sequence="AC", paired_msa_path="paired.a3m")
    result = dsub.DsubSubmitter(JobStore(tmp_path)).submit(JobSpec(entities=[entity]))
    assert not result.ok
    assert "provide both unpaired and paired MSA" in result.message
    assert list(tmp_path.iterdir()) == []


def test_template_only_preprocessing_skips_shards():
    entity = EntitySpec(entity_type=EntityType.PROTEIN, sequence="AC", paired_msa="", unpaired_msa="")
    spec = JobSpec(entities=[entity], run_inference=False, use_sharded_search=True)
    assert spec.inferred_run_data_pipeline
    assert "--shards-db-dir" not in render_job_run_sh(spec)
