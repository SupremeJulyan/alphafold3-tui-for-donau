"""Prepare AF3 input with MSAs and PDB templates, optionally using FASTA shards."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from functools import lru_cache
from heapq import merge
from itertools import islice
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


LEGACY_SHARD_CPUS = 4
FULL_NODE_SHARDS = 72
FULL_NODE_SHARD_CPUS = 8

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



def search(config, query, database, output, cpus, z):
    from alphafold3.data import parsers

    table = output.with_suffix(".tbl")
    command = [
        config.binary_path, "--noali", "-o", os.devnull, "-A", str(output),
        "--tblout", str(table), "--cpu", str(cpus), "-N", str(config.n_iter),
        "-E", str(config.e_value), "--incE", str(config.e_value),
        "--F1", "5e-4", "--F2", "5e-5", "--F3", "5e-7",
        "-Z", str(z), "--domZ", str(z),
    ]
    subprocess.run([*command, str(query), str(database)], check=True)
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


def read_shards(directory, name, count):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if int(manifest["shard_count"]) != count or manifest["shard_prefix"] != name:
        raise ValueError(f"Invalid shard manifest in {directory}")
    parts = [directory / f"{name}-{index:05d}-of-{count:05d}" for index in range(count)]
    if any(not part.is_file() for part in parts):
        raise ValueError(f"Expected {count} FASTA shards in {directory}")
    return manifest, parts


def search_database(args, config, query, work, name):
    print(f"Preparing MSA from {name}", flush=True)
    directory = args.shards / f"{name}.shards{args.shard_count}"
    count = args.shard_count
    manifest, parts = read_shards(directory, name, count)
    z = int(manifest["sequence_count_z_value"])
    if z <= 0:
        raise ValueError(f"Invalid shard manifest in {directory}")
    if count == FULL_NODE_SHARDS:
        threads = FULL_NODE_SHARD_CPUS
        workers = count
        if args.cpus < workers * threads:
            raise ValueError(f"{workers} Jackhmmer processes need {workers * threads} worker CPUs")
    else:
        threads = LEGACY_SHARD_CPUS
        workers = min(count, args.cpus // (threads + 1))
    print(f"Jackhmmer: {workers} concurrent processes, {threads} worker threads each", flush=True)
    started = perf_counter()
    status = "failed"
    try:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [
                pool.submit(search, config, query, part, work / f"{part.name}.sto", threads, z)
                for part in parts
            ]
            hits = list(islice(
                merge(*(future.result() for future in futures), key=lambda hit: hit[:3]),
                config.max_sequences - 1,
            ))
        status = "completed"
        return hits
    finally:
        elapsed = perf_counter() - started
        print(f"Sharded search {status}: {name} ({count} shards) in {elapsed:.2f}s", flush=True)


def count_nucleotides(path):
    """Count FASTA residues without counting headers or line wrapping."""
    headers = re.compile(rb"\n>[^\n]*")
    total = 0
    with path.open("rb") as fasta:
        while block := fasta.read(4 * 1024 * 1024):
            block += fasta.readline()
            total += len(headers.sub(b"", b"\n" + block).translate(None, b" \t\r\n\v\f"))
    return total


@lru_cache(maxsize=None)
def rna_database_size(parts, workers):
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return sum(pool.map(count_nucleotides, parts))


def rna_hits(config, query, sequence, database, work, cpus, megabases):
    output = work / f"{database.name}.sto"
    table = output.with_suffix(".tbl")
    command = [
        config.binary_path, "--rna", "--cpu", str(cpus), "--noali", "-o", os.devnull,
        "-E", str(config.e_value), "--F3", "0.02" if len(sequence) < 50 else "1e-5",
        "-A", str(output), "--tblout", str(table),
    ]
    command.extend(["-Z", str(megabases)])
    subprocess.run([*command, str(query), str(database)], check=True)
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


def search_rna_database(args, config, query, sequence, work, name):
    directory = args.shards / f"{name}.shards{args.shard_count}"
    threads = min(config.n_cpu, args.cpus - 1)
    manifest, parts = read_shards(directory, name, args.shard_count)
    workers = min(len(parts), args.cpus // (threads + 1))
    bases = manifest.get("nucleotide_count")
    if bases is None:
        bases = rna_database_size(tuple(parts), workers)
    if bases <= 0:
        raise ValueError(f"Invalid nucleotide count in {directory}")
    print(f"Preparing RNA MSA from {name} ({len(parts)} shards, {workers} concurrent)", flush=True)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        jobs = [
            pool.submit(rna_hits, config, query, sequence, part, work, threads, bases / 1e6)
            for part in parts
        ]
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


def socket_id(cpu):
    topology = Path(f"/sys/devices/system/cpu/cpu{cpu}/topology/physical_package_id")
    return int(topology.read_text())


def set_hmmer_affinity(cpus):
    os.sched_setaffinity(0, cpus)
    os.environ["HMMER_AFFINITY"] = ",".join(map(str, sorted(cpus)))


def bind_full_node_search():
    sockets = {}
    for cpu in os.sched_getaffinity(0):
        sockets.setdefault(socket_id(cpu), set()).add(cpu)
    if len(sockets) != 2:
        raise ValueError(f"Expected two available CPU sockets, found {len(sockets)}")
    cpus = set().union(*sockets.values())
    set_hmmer_affinity(cpus)
    print(f"MSA search bound to CPU sockets {sorted(sockets)} ({len(cpus)} CPUs)", flush=True)


def bind_search_socket():
    """Select a physical socket unused by the site's AF3 inference rankfile."""
    default_rankfile = (
        Path("/work_ssd/software/soft/app/vbaseapp/AlphaFold3/1.0-hpckit26.1.RC1")
        / "src/af3_repo/rankfiles"
        / f"rf{os.environ.get('NP') or '8'}x36_numa8_15"
    )
    rankfile = Path(os.environ.get("RANKFILE") or default_rankfile)
    inference_cpus = set()
    for line in rankfile.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        match = re.search(r"\bslot\s*=\s*([0-9,-]+)$", line)
        if not match:
            raise ValueError(f"Unsupported CPU binding in {rankfile}: {line}")
        for entry in match[1].split(","):
            first, _, last = entry.partition("-")
            inference_cpus.update(range(int(first), int(last or first) + 1))
    if not inference_cpus:
        raise ValueError(f"No inference CPUs found in {rankfile}")

    inference_sockets = {socket_id(cpu) for cpu in inference_cpus}
    available = {}
    for cpu in os.sched_getaffinity(0):
        socket = socket_id(cpu)
        if socket not in inference_sockets:
            available.setdefault(socket, set()).add(cpu)
    if not available:
        raise ValueError(f"No available CPU socket outside inference sockets {sorted(inference_sockets)}")
    socket, cpus = max(available.items(), key=lambda item: (len(item[1]), -item[0]))
    set_hmmer_affinity(cpus)
    print(f"MSA search bound to CPU socket {socket} ({len(cpus)} CPUs)", flush=True)


def configure_search_cpus(args, parser):
    if args.shard_count < 1 or args.nhmmer_cpus < 1:
        parser.error("shard count and nhmmer CPUs must be positive")
    full_node = args.shard_count == FULL_NODE_SHARDS
    try:
        if full_node:
            bind_full_node_search()
        else:
            bind_search_socket()
    except (OSError, ValueError) as exc:
        parser.error(f"Cannot bind MSA search CPUs: {exc}")
    args.cpus = min(args.cpus, len(os.sched_getaffinity(0)))
    if args.cpus < LEGACY_SHARD_CPUS + 1:
        parser.error(f"shard preparation requires at least {LEGACY_SHARD_CPUS + 1} CPUs")


def run_pipeline(data_pipeline, fold_input, args):
    from alphafold3.data import msa, msa_config

    if args.shards is None:
        return data_pipeline.process(fold_input)

    original_get_msa = msa.get_msa
    # AF3 searches multiple databases concurrently. Each shard group can take
    # the whole allocation, so only run one database search at a time here.
    search_lock = Lock()

    def get_msa(target_sequence, run_config, chain_poly_type, deduplicate=False):
        config = run_config.config
        name = Path(config.database_config.path).name
        with search_lock:
            if not (args.shards / f"{name}.shards{args.shard_count}").is_dir():
                return original_get_msa(target_sequence, run_config, chain_poly_type, deduplicate)
            with tempfile.TemporaryDirectory(prefix="af3-shards-") as directory:
                work = Path(directory)
                query = work / "query.fa"
                query.write_text(f">query\n{target_sequence}\n", encoding="ascii")
                if isinstance(config, msa_config.JackhmmerConfig):
                    hits = search_database(args, config, query, work, name)
                    a3m = f">query\n{target_sequence}\n" + "".join(
                        f">{description}\n{residues}\n"
                        for _, _, _, description, residues in hits
                    )
                else:
                    hits = search_rna_database(
                        args, config, query, target_sequence, work, name,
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

    with patch.object(msa, "get_msa", get_msa):
        return data_pipeline.process(fold_input)


def prepare_data_pipeline(args, parser):
    from alphafold3.common import folding_input
    from alphafold3.data import pipeline

    settings = {}
    for field, filename in DATABASES.items():
        if field == "pdb_database_path" and args.pdb_database_path is not None:
            candidates = [args.pdb_database_path]
        else:
            candidates = [root / filename for root in args.db_dir]
        database = next((path for path in candidates if path.exists()), None)
        if database is None:
            parser.error(f"database not found: {', '.join(map(str, candidates))}")
        settings[field] = str(database)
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
    parser.add_argument("--shards", type=Path)
    parser.add_argument("--shard-count", type=int, default=FULL_NODE_SHARDS)
    parser.add_argument("--db-dir", type=Path, action="append", required=True)
    parser.add_argument("--cpus", type=int, default=576)
    parser.add_argument("--nhmmer-cpus", type=int, default=8)
    parser.add_argument("--pdb-database-path", type=Path)
    parser.add_argument("--jackhmmer-cpus", type=int, default=8)
    parser.add_argument("--max-template-date", type=date.fromisoformat, default=date(2021, 9, 30))
    args = parser.parse_args()

    if args.shards is not None:
        configure_search_cpus(args, parser)
    prepare_data_pipeline(args, parser)


if __name__ == "__main__":
    main()
