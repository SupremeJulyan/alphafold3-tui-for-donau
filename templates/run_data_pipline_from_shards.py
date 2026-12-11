"""Prepare AF3 input with MSAs and PDB templates, optionally using FASTA shards."""

import argparse
from collections import deque
from concurrent.futures import ThreadPoolExecutor, wait
from datetime import date
from functools import lru_cache
from heapq import merge
from itertools import chain, islice
import json
import os
import re
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Lock
from time import perf_counter
from unittest.mock import patch


MAX_SEARCH_CPUS = 576
MAX_SHARD_THREADS = 8

DATABASES = {
    "small_bfd_database_path": "bfd-first_non_consensus_sequences.fasta",
    "mgnify_database_path": "mgy_clusters_2022_05.fa",
    "uniprot_cluster_annot_database_path": "uniprot_all_2021_04.fa",
    "uniref90_database_path": "uniref90_2022_05.fa",
    "ntrna_database_path": "nt_rna_2023_02_23_clust_seq_id_90_cov_80_rep_seq.fasta",
    "rfam_database_path": "rfam_14_9_clust_seq_id_90_cov_80_rep_seq.fasta",
    "rna_central_database_path": "rnacentral_active_seq_id_90_cov_80_linclust.fasta",
    "seqres_database_path": "pdb_seqres_2022_09_28.fasta",
    "pdb_database_path": "mmcif_files",
}



def search(config, query, database, output, cpus, z, cpu_set):
    from alphafold3.data import parsers

    table = output.with_suffix(".tbl")
    command = [
        config.binary_path, "--noali", "-o", os.devnull, "-A", str(output),
        "--tblout", str(table), "--cpu", str(cpus), "-N", str(config.n_iter),
        "-E", str(config.e_value), "--incE", str(config.e_value),
        "--F1", "5e-4", "--F2", "5e-5", "--F3", "5e-7",
        "-Z", str(z), "--domZ", str(z),
    ]
    run_hmmer([*command, str(query), str(database)], cpu_set)
    if not output.exists():
        return []
    scores = {}
    for line in table.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#"):
            name, _, _, _, evalue, score, *_ = line.split()
            scores[name] = (float(evalue), -float(score))
    with output.open(encoding="utf-8") as alignment:
        a3m = parsers.convert_stockholm_to_a3m(alignment)
    sequences, descriptions = parsers.parse_fasta(a3m)
    hits = []
    for residues, description in zip(sequences[1:], descriptions[1:]):
        name = description.split()[0].split("/")[0]
        if name in scores:
            hits.append((*scores[name], name, description, residues))
    hits.sort(key=lambda hit: hit[:3])
    return hits[:config.max_sequences - 1]


def find_shards(roots, name, count=None):
    for root in roots:
        if (root / "manifest.json").is_file():
            manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
            if manifest.get("shard_prefix") == name:
                return root
        pattern = f"{name}.shards{count}" if count is not None else f"{name}.shards*"
        candidates = sorted(path for path in root.glob(pattern) if path.is_dir())
        if len(candidates) > 1:
            raise ValueError(f"Multiple shard sets for {name} in {root}; specify one shard directory")
        if candidates:
            return candidates[0]
    return None


def read_shards(directory, name):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    count = int(manifest["shard_count"])
    if not 1 <= count <= MAX_SEARCH_CPUS or manifest["shard_prefix"] != name:
        raise ValueError(f"Invalid shard manifest in {directory}")
    parts = [directory / f"{name}-{index:05d}-of-{count:05d}" for index in range(count)]
    if any(not part.is_file() for part in parts):
        raise ValueError(f"Expected {count} FASTA shards in {directory}")
    return manifest, parts


def shard_threads(count, requested, available):
    budget = min(MAX_SEARCH_CPUS, available)
    if count > budget:
        raise ValueError(f"{count} shard processes need at least {count} CPUs; available: {budget}")
    return min(requested, MAX_SHARD_THREADS, budget // count)


def read_numa_cpu_groups(available, root=Path("/sys/devices/system/node")):
    remaining = set(available)
    groups = []
    paths = sorted(root.glob("node[0-9]*/cpulist"), key=lambda path: int(path.parent.name[4:]))
    for path in paths:
        cpus = set()
        for entry in path.read_text(encoding="ascii").strip().split(","):
            if entry:
                first, _, last = entry.partition("-")
                cpus.update(range(int(first), int(last or first) + 1))
        local = remaining & cpus
        if local:
            groups.append(sorted(local))
            remaining.difference_update(local)
    if remaining:
        groups.append(sorted(remaining))
    return groups


def allocate_shard_cpus(groups, workers, threads):
    nodes = [deque(cpus) for cpus in groups]
    assignments = []
    while len(assignments) < workers:
        eligible = [node for node in nodes if len(node) >= threads]
        if not eligible:
            break
        count = min(len(eligible), workers - len(assignments))
        for index in range(count):
            node = eligible[index * len(eligible) // count]
            assignments.append(tuple(node.popleft() for _ in range(threads)))

    # Use leftover CPUs together when node sizes cannot fit all complete groups.
    remaining = iter(chain.from_iterable(nodes))
    while len(assignments) < workers:
        cpus = tuple(islice(remaining, threads))
        if len(cpus) != threads:
            raise ValueError("Not enough CPUs in the NUMA allocation for all shards")
        assignments.append(cpus)
    return assignments


def run_hmmer(command, cpu_set):
    previous = os.sched_getaffinity(0)
    env = {**os.environ, "HMMER_AFFINITY": ",".join(map(str, sorted(cpu_set)))}
    os.sched_setaffinity(0, cpu_set)
    try:
        subprocess.run(command, check=True, env=env)
    finally:
        os.sched_setaffinity(0, previous)


def search_database(args, config, query, work, name, pool):
    print(f"Preparing MSA from {name}", flush=True)
    directory = args.sharded_databases[name]
    manifest, parts = read_shards(directory, name)
    z = int(manifest["sequence_count_z_value"])
    if z <= 0:
        raise ValueError(f"Invalid shard manifest in {directory}")
    workers = len(parts)
    threads = shard_threads(workers, config.n_cpu, args.cpus)
    cpu_sets = allocate_shard_cpus(args.numa_cpus, workers, threads)
    print(f"Jackhmmer: {workers} concurrent processes, {threads} worker threads each", flush=True)
    started = perf_counter()
    status = "failed"
    try:
        futures = [
            pool.submit(search, config, query, part, work / f"{part.name}.sto", threads, z, cpu_set)
            for part, cpu_set in zip(parts, cpu_sets)
        ]
        # Let every shard finish before an error can close the query's temp directory.
        wait(futures)
        hits = list(islice(
            merge(*(future.result() for future in futures), key=lambda hit: hit[:3]),
            config.max_sequences - 1,
        ))
        status = "completed"
        return hits
    finally:
        elapsed = perf_counter() - started
        print(f"Sharded search {status}: {name} ({workers} shards) in {elapsed:.2f}s", flush=True)


@lru_cache(maxsize=None)
def count_nucleotides(path):
    """Count FASTA residues without counting headers or line wrapping."""
    headers = re.compile(rb"\n>[^\n]*")
    total = 0
    with path.open("rb") as fasta:
        while block := fasta.read(4 * 1024 * 1024):
            block += fasta.readline()
            total += len(headers.sub(b"", b"\n" + block).translate(None, b" \t\r\n\v\f"))
    return total


def rna_hits(config, query, sequence, database, work, cpus, megabases, cpu_set):
    output = work / f"{database.name}.sto"
    table = output.with_suffix(".tbl")
    command = [
        config.binary_path, "--rna", "--cpu", str(cpus), "--noali", "-o", os.devnull,
        "-E", str(config.e_value), "--F3", "0.02" if len(sequence) < 50 else "1e-5",
        "-A", str(output), "--tblout", str(table),
    ]
    command.extend(["-Z", str(megabases)])
    run_hmmer([*command, str(query), str(database)], cpu_set)
    if not output.exists():
        return []

    rows = {}
    with output.open(encoding="utf-8") as alignment:
        for line in alignment:
            if line.startswith(("#", "//")) or not line.strip():
                continue
            name, residues = line.split()
            rows.setdefault(name, []).append(residues)
    hits = []
    with table.open(encoding="utf-8") as scores:
        for line in scores:
            if line.startswith("#") or not line.strip():
                continue
            fields = line.split()
            name = f"{fields[0]}/{fields[6]}-{fields[7]}"
            if name in rows:
                residues = "".join(rows.pop(name)).replace("-", "").replace(".", "").upper()
                hits.append((float(fields[12]), -float(fields[13]), name, residues))
    if rows:
        raise ValueError(f"Nhmmer alignment rows missing from hit table: {output}")
    hits.sort()
    return hits[:config.max_sequences - 1]


def search_rna_database(args, config, query, sequence, work, name, pool):
    directory = args.sharded_databases[name]
    manifest, parts = read_shards(directory, name)
    workers = len(parts)
    threads = shard_threads(workers, config.n_cpu, args.cpus)
    cpu_sets = allocate_shard_cpus(args.numa_cpus, workers, threads)
    bases = manifest.get("nucleotide_count")
    if bases is None:
        counts = [pool.submit(count_nucleotides, part) for part in parts]
        wait(counts)
        bases = sum(count.result() for count in counts)
    if bases <= 0:
        raise ValueError(f"Invalid nucleotide count in {directory}")
    print(f"Preparing RNA MSA from {name} ({workers} shards, {threads} worker threads each)", flush=True)
    jobs = [
        pool.submit(rna_hits, config, query, sequence, part, work, threads, bases / 1e6, cpu_set)
        for part, cpu_set in zip(parts, cpu_sets)
    ]
    wait(jobs)
    return list(islice(merge(*(job.result() for job in jobs)), config.max_sequences - 1))


def align_rna_hits(config, sequence, hits):
    from alphafold3.data import parsers
    from alphafold3.data.tools import hmmalign, hmmbuild

    query = f">query\n{sequence}\n"
    if not hits:
        return query

    sequences = "".join(
        f">hit_{index}\n{residues}\n" for index, (_, _, _, residues) in enumerate(hits)
    )
    builder = hmmbuild.Hmmbuild(binary_path=config.hmmbuild_binary_path, alphabet="rna")
    aligner = hmmalign.Hmmalign(config.hmmalign_binary_path)
    profile = builder.build_profile_from_a3m(query)
    aligned = aligner.align_sequences_to_profile(profile=profile, sequences_a3m=sequences)
    rows = {
        name: residues
        for residues, name in parsers.lazy_parse_fasta_string(aligned)
    }
    return query + "".join(
        f">{name}\n{rows[f'hit_{index}']}\n" for index, (_, _, name, _) in enumerate(hits)
    )


def configure_search_cpus(args, parser):
    if min(args.cpus, args.jackhmmer_cpus, args.nhmmer_cpus) < 1:
        parser.error("CPU counts must be positive")
    if args.shard_count is not None and args.shard_count < 1:
        parser.error("shard count must be positive")
    if args.sharded_databases:
        shard_count = max(
            len(read_shards(directory, name)[1])
            for name, directory in args.sharded_databases.items()
        )
        args.cpus = min(args.cpus, MAX_SEARCH_CPUS, shard_count * MAX_SHARD_THREADS)
        available = os.sched_getaffinity(0)
        # This queue starts jobs on the last (isolated) CPU of each 38-CPU group.
        isolated_cpus = {group * 38 + 37 for group in range(16)}
        if available == isolated_cpus:
            compute_cpus = {
                group * 38 + offset
                for group in range(16)
                for offset in range(36)
            }
            compute_cpus = set(sorted(compute_cpus)[:args.cpus])
            try:
                os.sched_setaffinity(0, compute_cpus)
            except OSError as error:
                parser.error(f"Cannot bind MSA search to {len(compute_cpus)} compute CPUs: {error}")
            available = os.sched_getaffinity(0)
            print(f"MSA search rebound to {len(available)} compute CPUs", flush=True)
        args.cpus = min(args.cpus, MAX_SEARCH_CPUS, len(available))
        args.numa_cpus = read_numa_cpu_groups(available)
        os.environ["HMMER_AFFINITY"] = ",".join(map(str, sorted(available)))
        print(
            f"MSA shard search CPU budget: {args.cpus}, NUMA CPU groups: "
            f"{[len(group) for group in args.numa_cpus]}",
            flush=True,
        )


def run_pipeline(data_pipeline, fold_input, args):
    from alphafold3.data import msa, msa_config

    if not args.sharded_databases:
        return data_pipeline.process(fold_input)

    original_get_msa = msa.get_msa
    # AF3 searches multiple databases concurrently. Each shard group can take
    # the whole allocation, so only run one database search at a time here.
    search_lock = Lock()

    def get_msa(target_sequence, run_config, chain_poly_type, deduplicate=False):
        config = run_config.config
        name = Path(config.database_config.path).name
        with search_lock:
            if name not in args.sharded_databases:
                return original_get_msa(target_sequence, run_config, chain_poly_type, deduplicate)
            with tempfile.TemporaryDirectory(prefix="af3-shards-") as directory:
                work = Path(directory)
                query = work / "query.fa"
                query.write_text(f">query\n{target_sequence}\n", encoding="ascii")
                if isinstance(config, msa_config.JackhmmerConfig):
                    hits = search_database(args, config, query, work, name, pool)
                    a3m = f">query\n{target_sequence}\n" + "".join(
                        f">{description}\n{residues}\n"
                        for _, _, _, description, residues in hits
                    )
                else:
                    hits = search_rna_database(
                        args, config, query, target_sequence, work, name, pool,
                    )
                    a3m = align_rna_hits(
                        config, target_sequence, hits,
                    )
            return msa.Msa.from_a3m(
                query_sequence=target_sequence,
                chain_poly_type=chain_poly_type,
                a3m=a3m,
                max_depth=run_config.crop_size,
                deduplicate=deduplicate,
            )

    with ThreadPoolExecutor(max_workers=args.cpus) as pool:
        with patch.object(msa, "get_msa", get_msa):
            return data_pipeline.process(fold_input)


def prepare_data_pipeline(args, parser):
    from alphafold3.common import folding_input
    from alphafold3.data import pipeline

    settings = {}
    args.sharded_databases = {}
    for field, filename in DATABASES.items():
        if (args.shards_db_dir or args.auto_shards or args.shards is not None) and field not in {
            "seqres_database_path", "pdb_database_path",
        }:
            try:
                shard_dir = find_shards(args.shards_db_dir or args.db_dir, filename)
                if shard_dir is None and args.shards is not None:
                    shard_dir = find_shards([args.shards], filename, args.shard_count)
            except (OSError, ValueError) as exc:
                parser.error(str(exc))
            if shard_dir is not None:
                args.sharded_databases[filename] = shard_dir
                # DataPipeline uses the basename to select the intercepted MSA search.
                settings[field] = str(shard_dir / filename)
                continue
        if field == "pdb_database_path" and args.pdb_database_path is not None:
            candidates = [args.pdb_database_path]
        else:
            candidates = [root / filename for root in args.db_dir]
        database = next((path for path in candidates if path.exists()), None)
        if database is None:
            parser.error(f"database not found: {', '.join(map(str, candidates))}")
        settings[field] = str(database)
    configure_search_cpus(args, parser)
    for binary in ("jackhmmer", "nhmmer", "hmmalign", "hmmbuild", "hmmsearch"):
        path = shutil.which(binary)
        if path is None:
            parser.error(f"{binary} is missing from PATH")
        settings[f"{binary}_binary_path"] = path

    config = pipeline.DataPipelineConfig(
        **settings,
        jackhmmer_n_cpu=args.jackhmmer_cpus,
        nhmmer_n_cpu=args.nhmmer_cpus,
        max_template_date=args.max_template_date,
    )
    fold_input, = folding_input.load_fold_inputs_from_path(args.input)
    result = run_pipeline(pipeline.DataPipeline(config), fold_input, args)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(result.to_json() + "\n", encoding="utf-8")
    print(f"Prepared AF3 input: {args.output}")



def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--auto-shards", action="store_true", help="Detect shards in --db-dir")
    parser.add_argument("--shards-db-dir", "--shards_db_dir", type=Path, action="append", default=[])
    parser.add_argument("--shards", type=Path)
    parser.add_argument("--shard-count", type=int, help="Select a shard count in the fallback directory")
    parser.add_argument("--db-dir", type=Path, action="append", required=True)
    parser.add_argument("--cpus", type=int, default=MAX_SEARCH_CPUS)
    parser.add_argument("--nhmmer-cpus", type=int, default=8)
    parser.add_argument("--pdb-database-path", type=Path)
    parser.add_argument("--jackhmmer-cpus", type=int, default=8)
    parser.add_argument("--max-template-date", type=date.fromisoformat, default=date(2021, 9, 30))
    args = parser.parse_args()

    prepare_data_pipeline(args, parser)


if __name__ == "__main__":
    main()
