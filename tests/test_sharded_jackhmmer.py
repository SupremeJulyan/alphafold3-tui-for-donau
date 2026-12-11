"""Check the production 72-shard Jackhmmer allocation."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import runpy
from threading import Barrier
from types import SimpleNamespace

import pytest

TEMPLATE = Path(__file__).resolve().parents[1] / "templates" / "run_data_pipline_from_shards.py"


def test_72_shards_use_72_concurrent_eight_thread_searches(tmp_path, monkeypatch):
    module = runpy.run_path(str(TEMPLATE))
    search_database = module["search_database"]
    namespace = search_database.__globals__
    database = "database.fasta"
    (tmp_path / f"{database}.shards72").mkdir()
    parts = [tmp_path / f"shard-{i}" for i in range(72)]
    monkeypatch.setitem(namespace, "read_shards", lambda *_: (
        {"sequence_count_z_value": 100}, parts,
    ))
    all_started = Barrier(len(parts))

    def search(config, query, part, output, threads, z, cpu_set):
        assert len(cpu_set) == threads
        assert threads == 8
        assert z == 100
        all_started.wait(timeout=10)
        return [(0.0, 0.0, part.name, part.name, part)]

    monkeypatch.setitem(namespace, "search", search)
    args = SimpleNamespace(sharded_databases={database: tmp_path}, cpus=576,
                           numa_cpus=[range(288), range(288, 576)])
    config = SimpleNamespace(max_sequences=73, n_cpu=8)
    with ThreadPoolExecutor(max_workers=72) as pool:
        hits = search_database(args, config, None, tmp_path, database, pool)
        assert [hit[-1] for hit in hits] == sorted(parts)
        args.cpus = 71
        with pytest.raises(ValueError, match="72 shard processes need at least 72 CPUs"):
            search_database(args, config, None, tmp_path, database, pool)


def test_detects_custom_shard_count_and_caps_worker_threads(tmp_path):
    import json

    module = runpy.run_path(str(TEMPLATE))
    database = "database.fasta"
    directory = tmp_path / f"{database}.shards100"
    directory.mkdir()
    (directory / "manifest.json").write_text(json.dumps({
        "shard_prefix": database, "shard_count": 100, "sequence_count_z_value": 100,
    }))
    for index in range(100):
        (directory / f"{database}-{index:05d}-of-00100").touch()

    assert module["find_shards"]([tmp_path], database) == directory
    assert module["find_shards"]([directory], database) == directory
    _, parts = module["read_shards"](directory, database)
    assert len(parts) == 100
    assert module["shard_threads"](36, 16, 576) == 8
    assert module["shard_threads"](len(parts), 8, 600) == 5
    assert module["shard_threads"](len(parts), 8, 300) == 3


def test_pipeline_reuses_one_pool_for_protein_and_rna(tmp_path, monkeypatch):
    import sys
    from types import ModuleType

    module = runpy.run_path(str(TEMPLATE))
    run_pipeline = module["run_pipeline"]
    namespace = run_pipeline.__globals__
    package = ModuleType("alphafold3")
    package.data = ModuleType("alphafold3.data")
    original_get_msa = lambda *args: None
    package.data.msa = SimpleNamespace(
        get_msa=original_get_msa,
        Msa=SimpleNamespace(from_a3m=lambda **kwargs: kwargs),
    )

    class JackhmmerConfig(SimpleNamespace):
        pass

    package.data.msa_config = SimpleNamespace(JackhmmerConfig=JackhmmerConfig)
    monkeypatch.setitem(sys.modules, "alphafold3", package)
    monkeypatch.setitem(sys.modules, "alphafold3.data", package.data)
    created = []
    used = []

    def make_pool(**kwargs):
        pool = ThreadPoolExecutor(**kwargs)
        created.append(pool)
        return pool

    def search(*args):
        used.append(args[-1])
        return []

    monkeypatch.setitem(namespace, "ThreadPoolExecutor", make_pool)
    monkeypatch.setitem(namespace, "search_database", search)
    monkeypatch.setitem(namespace, "search_rna_database", search)
    monkeypatch.setitem(namespace, "align_rna_hits", lambda *_: ">query\nACGU\n")

    names = ("first.fa", "second.fa", "rna.fa")

    def process(_):
        for name in names:
            config_type = SimpleNamespace if name == "rna.fa" else JackhmmerConfig
            config = config_type(database_config=SimpleNamespace(path=tmp_path / name))
            run_config = SimpleNamespace(config=config, crop_size=None)
            package.data.msa.get_msa("ACGU", run_config, "chain")

    args = SimpleNamespace(cpus=2, sharded_databases=dict.fromkeys(names, tmp_path))
    run_pipeline(SimpleNamespace(process=process), None, args)
    assert len(created) == 1
    assert used == created * len(names)
    assert package.data.msa.get_msa is original_get_msa


def test_numa_placement_spreads_shards_and_keeps_cpu_sets_disjoint(tmp_path):
    from collections import Counter

    module = runpy.run_path(str(TEMPLATE))
    for index in range(16):
        node = tmp_path / f"node{index}"
        node.mkdir()
        (node / "cpulist").write_text(f"{index * 36}-{index * 36 + 35}\n")
    groups = module["read_numa_cpu_groups"](set(range(576)), tmp_path)
    assignments = module["allocate_shard_cpus"](groups, 64, 8)
    assert Counter(cpus[0] // 36 for cpus in assignments) == dict.fromkeys(range(16), 4)
    assert all(len({cpu // 36 for cpu in cpus}) == 1 for cpus in assignments)
    assert len({cpu for cpus in assignments for cpu in cpus}) == 512

    assignments = module["allocate_shard_cpus"](groups, 72, 8)
    assert len(assignments) == 72
    assert len({cpu for cpus in assignments for cpu in cpus}) == 576
    assert sum(len({cpu // 36 for cpu in cpus}) > 1 for cpus in assignments) == 8
    assert module["read_numa_cpu_groups"]({1, 35, 36, 500}, tmp_path) == [[1, 35], [36], [500]]


def test_hmmer_inherits_cpu_set_and_worker_recovers_it_on_failure(monkeypatch):
    import os

    run_hmmer = runpy.run_path(str(TEMPLATE))["run_hmmer"]
    previous = os.sched_getaffinity(0)
    selected = {min(previous)}

    def fail(command, *, check, env):
        assert os.sched_getaffinity(0) == selected
        assert env["HMMER_AFFINITY"] == str(min(previous))
        raise RuntimeError("simulated search failure")

    monkeypatch.setattr(run_hmmer.__globals__["subprocess"], "run", fail)
    with pytest.raises(RuntimeError, match="simulated search failure"):
        run_hmmer(["jackhmmer"], selected)
    assert os.sched_getaffinity(0) == previous


@pytest.mark.parametrize("isolated", [True, False])
@pytest.mark.parametrize("shard_count", [8, 64, 72, 100])
def test_search_rebinds_queue_isolated_cpus(monkeypatch, isolated, shard_count):
    import argparse

    configure = runpy.run_path(str(TEMPLATE))["configure_search_cpus"]
    initial = {group * 38 + 37 for group in range(16)} if isolated else {0, 1}
    current = [initial]
    bindings = []

    def bind(pid, cpus):
        bindings.append(set(cpus))
        current[0] = set(cpus)

    monkeypatch.setattr(configure.__globals__["os"], "sched_getaffinity", lambda pid: current[0])
    monkeypatch.setattr(configure.__globals__["os"], "sched_setaffinity", bind)
    monkeypatch.setenv("HMMER_AFFINITY", "")
    monkeypatch.setitem(configure.__globals__, "read_numa_cpu_groups", lambda cpus: [sorted(cpus)])
    monkeypatch.setitem(configure.__globals__, "read_shards",
                        lambda directory, name: ({}, [None] * shard_count))
    args = SimpleNamespace(cpus=576, jackhmmer_cpus=8, nhmmer_cpus=8,
                           shard_count=shard_count, sharded_databases={"db": Path(".")})
    configure(args, argparse.ArgumentParser())
    budget = min(576, shard_count * 8)
    compute_cpus = sorted(group * 38 + offset for group in range(16) for offset in range(36))
    expected = set(compute_cpus[:budget])
    assert bindings == ([expected] if isolated else [])
    assert args.cpus == (budget if isolated else 2)
    assert set(args.numa_cpus[0]) == (expected if isolated else initial)
    assert configure.__globals__["os"].environ["HMMER_AFFINITY"] == ",".join(map(str, sorted(current[0])))
