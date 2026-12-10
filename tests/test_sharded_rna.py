"""Exercise the RNA-only job and sharded MSA preparation."""

from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
from types import SimpleNamespace

import pytest

from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.script import render_job_run_sh

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "run_data_pipline_from_shards.py"
QUERY = "ACGUGUUGACCUACGUAGGCUAAUGAAUUGCCGAUGCUGAAGCCCUAGUCAGACGUUUGC"


def test_rna_only_job_enables_sharding(monkeypatch):
    from af3_tui.backend import flags
    from af3_tui.backend.config import load_yaml
    from af3_tui.paths import config_dir

    bundled_flags = load_yaml(config_dir() / "run_alphafold_flags.yaml")
    monkeypatch.setattr(flags, "load_flag_defs", lambda: bundled_flags)
    rna = EntitySpec(entity_type=EntityType.RNA, sequence=QUERY)
    job = JobSpec(
        entities=[rna], run_inference=False, use_sharded_search=True,
        flag_overrides={"nhmmer_n_cpu": 2},
    )
    assert job.can_use_sharded_search
    script = render_job_run_sh(job)
    command = shlex.split(next(line for line in script.replace("\\\n", " ").splitlines() if TEMPLATE.name in line))
    assert Path(command[command.index("--db-dir") + 1]).name == "public_databases"
    assert Path(command[command.index("--shards-db-dir") + 1]).name == "public_databases_shards_64"
    assert "--shard-count" not in command
    assert command[command.index("--nhmmer-cpus") + 1] == "2"


def test_rna_shards_merge_hits(tmp_path, monkeypatch, capsys):
    if not shutil.which("nhmmer"):
        pytest.skip("HMMER binaries are required")
    module = runpy.run_path(str(TEMPLATE))
    sharded_databases = [module["DATABASES"][key] for key in (
        "rna_central_database_path", "ntrna_database_path",
    )]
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

    query = tmp_path / "query.fa"
    query.write_text(f">query\n{QUERY}\n")
    directories = {name: module["find_shards"]([shard_root], name) for name in sharded_databases}
    numa_cpus = module["read_numa_cpu_groups"](os.sched_getaffinity(0))
    if sum(map(len, numa_cpus)) < 4:
        pytest.skip("Four CPUs are required for the two-shard search")
    args = SimpleNamespace(sharded_databases=directories, cpus=9, numa_cpus=numa_cpus)
    config = SimpleNamespace(binary_path=shutil.which("nhmmer"), n_cpu=2,
                             e_value=0.001, max_sequences=10000)
    namespace = module["search_rna_database"].__globals__
    run = namespace["subprocess"].run
    calls = []

    def record_command(command, **kwargs):
        calls.append(command)
        return run(command, **kwargs)

    monkeypatch.setattr(namespace["subprocess"], "run", record_command)
    with ThreadPoolExecutor(max_workers=2) as pool:
        for index, name in enumerate(sharded_databases):
            hits = module["search_rna_database"](args, config, query, QUERY, tmp_path, name, pool)
            assert {hit[2].split("/")[0] for hit in hits} == {
                f"shard_{index}_0", f"shard_{index}_1",
            }
    assert len(calls) == 4
    assert all(float(call[call.index("-Z") + 1]) == 2 * len(QUERY) / 1e6 for call in calls)
    assert capsys.readouterr().out.count("(2 shards") == 2
