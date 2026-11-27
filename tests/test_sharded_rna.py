"""Exercise the RNA-only job and sharded MSA preparation."""

import json
from pathlib import Path
import runpy
import shlex
import shutil
import sys

import pytest

from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.script import render_job_run_sh

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "run_data_pipline_from_shards.py"
QUERY = "ACGUGUUGACCUACGUAGGCUAAUGAAUUGCCGAUGCUGAAGCCCUAGUCAGACGUUUGC"


def test_rna_only_job_enables_sharding():
    rna = EntitySpec(entity_type=EntityType.RNA, sequence=QUERY)
    job = JobSpec(
        entities=[rna], run_inference=False, use_sharded_search=True,
        flag_overrides={"nhmmer_n_cpu": 2},
    )
    assert job.can_use_sharded_search
    script = render_job_run_sh(job)
    command = shlex.split(next(line for line in script.splitlines() if TEMPLATE.name in line))
    assert Path(command[command.index("--shards") + 1]).name == "public_databases_shards_72"
    assert command[command.index("--shard-count") + 1] == "72"
    assert command[command.index("--nhmmer-cpus") + 1] == "2"


def test_rna_shards_generate_a3m(tmp_path, monkeypatch, capsys):
    if not all(shutil.which(name) for name in ("nhmmer", "hmmbuild", "hmmalign")):
        pytest.skip("HMMER binaries are required")
    module = runpy.run_path(str(TEMPLATE))
    rfam, *sharded_databases = module["RNA_DATABASES"]
    db_dir = tmp_path / "db"
    db_dir.mkdir()
    rfam_hit = QUERY[:20] + "A" + QUERY[21:]
    (db_dir / rfam).write_text(f">rfam\n{rfam_hit}\n")
    shard_root = tmp_path / "shards"
    for index, name in enumerate(sharded_databases):
        directory = shard_root / f"{name}.shards2"
        directory.mkdir(parents=True)
        (directory / "manifest.json").write_text(json.dumps({
            "shard_count": 2, "shard_prefix": name,
        }))
        variant = QUERY[:20] + "CG"[index] + QUERY[21:]
        for shard, residues in enumerate((QUERY, variant)):
            part = directory / f"{name}-{shard:05d}-of-00002"
            part.write_text(
                f">shard_{index}_{shard} metadata\n{residues[:30]}\n{residues[30:]}\n"
            )
            assert module["count_nucleotides"](part) == len(QUERY)

    source = tmp_path / "input.json"
    output = tmp_path / "output.json"
    chain = {"sequence": QUERY}
    source.write_text(json.dumps({"sequences": [
        {"rna": chain},
        {"rna": chain},
        {"rna": dict(chain, unpairedMsa="")},
        {"rna": dict(chain, unpairedMsaPath="existing.a3m")},
    ]}))
    monkeypatch.setattr(sys, "argv", [
        str(TEMPLATE), "--input", str(source), "--output", str(output),
        "--shards", str(shard_root), "--shard-count", "2", "--db-dir", str(db_dir),
        "--cpus", "9", "--nhmmer-cpus", "2",
    ])
    namespace = module["main"].__globals__
    monkeypatch.setitem(namespace, "bind_search_socket", lambda: None)
    monkeypatch.setitem(
        namespace, "prepare_data_pipeline",
        lambda args, parser, data: args.output.write_text(json.dumps(data)),
    )
    calls = []
    run = namespace["subprocess"].run

    def record_command(command, **kwargs):
        if Path(command[0]).name == "nhmmer":
            calls.append(command)
        return run(command, **kwargs)

    monkeypatch.setattr(namespace["subprocess"], "run", record_command)
    module["main"]()
    assert len(calls) == 5
    assert "-Z" not in calls[0]
    assert all(float(call[call.index("-Z") + 1]) == 2 * len(QUERY) / 1e6
               for call in calls[1:])

    results = [item["rna"] for item in json.loads(output.read_text())["sequences"]]
    aligned = results[0]["unpairedMsa"]
    assert aligned.startswith(f">query\n{QUERY}\n")
    assert "rfam/" in aligned and "shard_0_1/" in aligned and "shard_1_1/" in aligned
    assert aligned.splitlines().count(QUERY) == 1
    assert results[1]["unpairedMsa"] == aligned
    assert results[2]["unpairedMsa"] == ""
    assert results[3]["unpairedMsaPath"] == "existing.a3m"
    assert capsys.readouterr().out.count("(2 shards") == 2
