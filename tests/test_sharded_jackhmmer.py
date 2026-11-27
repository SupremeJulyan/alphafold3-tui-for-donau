"""Check the production 72-shard Jackhmmer allocation."""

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

    def search(config, query, part, output, threads, z):
        assert threads == 8
        assert z == 100
        all_started.wait(timeout=10)
        return [(0.0, 0.0, part.name, part.name, part)]

    monkeypatch.setitem(namespace, "search", search)
    args = SimpleNamespace(shards=tmp_path, shard_count=72, cpus=576)
    config = SimpleNamespace(max_sequences=73)
    hits = search_database(args, config, None, tmp_path, database)
    assert [hit[-1] for hit in hits] == sorted(parts)
    args.cpus -= 1
    with pytest.raises(ValueError, match="576 worker CPUs"):
        search_database(args, config, None, tmp_path, database)
