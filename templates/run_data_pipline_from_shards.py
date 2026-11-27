"""Prepare AF3 input with MSAs and PDB templates, optionally using FASTA shards."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from datetime import date
from functools import lru_cache
from heapq import merge
from itertools import islice
import json
import os
import re
from pathlib import Path
import shutil
import string
import subprocess
import tempfile
from time import perf_counter


LEGACY_SHARD_CPUS = 4
FULL_NODE_SHARDS = 72
FULL_NODE_SHARD_CPUS = 8

UNIREF = "uniref90_2022_05.fa"
UNIPROT = "uniprot_all_2021_04.fa"
MGY = "mgy_clusters_2022_05.fa"
SHARDED_PROTEIN_DATABASES = (UNIREF, MGY, UNIPROT)
UNPAIRED = (UNIREF, "bfd-first_non_consensus_sequences.fasta", MGY)
RNA_DATABASES = (
    "rfam_14_9_clust_seq_id_90_cov_80_rep_seq.fasta",
    "rnacentral_active_seq_id_90_cov_80_linclust.fasta",
    "nt_rna_2023_02_23_clust_seq_id_90_cov_80_rep_seq.fasta",
)
RNA_HIT_LIMIT = 9999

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



def read_stockholm(path, sequence):
    rows = {}
    descriptions = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        fields = line.split(maxsplit=3)
        if len(fields) == 4 and fields[0] == "#=GS" and fields[2] == "DE":
            descriptions[fields[1]] = fields[3]
        elif len(fields) == 2 and not line.startswith("#"):
            name, alignment = fields
            rows.setdefault(name, []).append(alignment)
    query = "".join(rows.pop("query", ()))
    if query.replace("-", "").replace(".", "").upper() != sequence:
        raise ValueError(f"Missing or invalid query alignment in {path}")
    for name, chunks in rows.items():
        alignment = "".join(chunks)
        if len(alignment) != len(query):
            raise ValueError(f"Invalid alignment width in {path}")
        a3m = "".join(
            (base.upper() if base not in "-." else "-")
            if column not in "-."
            else (base.lower() if base not in "-." else "")
            for column, base in zip(query, alignment)
        )
        yield name, descriptions.get(name, ""), a3m


def search(binary, query, sequence, database, output, cpus, z=None):
    command = [
        binary, "--noali", "-o", os.devnull, "-A", str(output),
        "--cpu", str(cpus), "-N", "1", "-E", "1e-4", "--incE", "1e-4",
        "--F1", "5e-4", "--F2", "5e-5", "--F3", "5e-7",
    ]
    if z is not None:
        # Match AlphaFold Server: use global Z and let Jackhmmer infer domZ.
        command.extend(["-Z", str(z)])
    subprocess.run([*command, str(query), str(database)], check=True)
    return list(read_stockholm(output, sequence)) if output.exists() else []


def read_shards(directory, name, count):
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    if int(manifest["shard_count"]) != count or manifest["shard_prefix"] != name:
        raise ValueError(f"Invalid shard manifest in {directory}")
    parts = [directory / f"{name}-{index:05d}-of-{count:05d}" for index in range(count)]
    if any(not part.is_file() for part in parts):
        raise ValueError(f"Expected {count} FASTA shards in {directory}")
    return manifest, parts


def search_database(args, binary, query, sequence, work, name):
    print(f"Preparing MSA from {name}", flush=True)
    directory = args.shards / f"{name}.shards{args.shard_count}"
    if not directory.is_dir():
        roots = [args.shards.parent / "public_databases", *args.db_dir]
        database = next((root / name for root in roots if (root / name).is_file()), None)
        if database is None:
            raise FileNotFoundError(name)
        return search(binary, query, sequence, database, work / name, min(8, args.cpus - 1))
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
                pool.submit(search, binary, query, sequence, part, work / f"{part.name}.sto", threads, z)
                for part in parts
            ]
            hits = [hit for future in futures for hit in future.result()]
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


def rna_hits(binary, query, sequence, database, work, cpus, megabases=None):
    output = work / f"{database.name}.sto"
    table = output.with_suffix(".tbl")
    command = [
        binary, "--rna", "--cpu", str(cpus), "--noali", "-o", os.devnull,
        "-E", "0.001", "--F3", "0.02" if len(sequence) < 50 else "1e-5",
        "-A", str(output), "--tblout", str(table),
    ]
    if megabases is not None:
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
    return hits[:RNA_HIT_LIMIT]


def search_rna_database(args, binary, query, sequence, work, name):
    directory = args.shards / f"{name}.shards{args.shard_count}"
    threads = min(args.nhmmer_cpus, args.cpus - 1)
    if not directory.is_dir():
        roots = [*args.db_dir, args.shards.parent / "public_databases"]
        database = next((root / name for root in roots if (root / name).is_file()), None)
        if database is None:
            raise FileNotFoundError(name)
        return rna_hits(binary, query, sequence, database, work, threads)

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
            pool.submit(rna_hits, binary, query, sequence, part, work, threads, bases / 1e6)
            for part in parts
        ]
        return list(islice(merge(*(job.result() for job in jobs)), RNA_HIT_LIMIT))


def prepare_rna_msa(args, query, sequence, work):
    nhmmer, hmmbuild, hmmalign = (find_binary(name) for name in ("nhmmer", "hmmbuild", "hmmalign"))
    hits = []
    for database in RNA_DATABASES:
        hits.extend(search_rna_database(args, nhmmer, query, sequence, work, database))
    if not hits:
        return f">query\n{sequence}\n"

    sequences = work / "rna_hits.fasta"
    profile = work / "rna_query.hmm"
    aligned = work / "rna_hits.a2m"
    sequences.write_text("".join(
        f">hit_{index}\n{residues}\n" for index, (_, _, _, residues) in enumerate(hits)
    ), encoding="ascii")
    subprocess.run([hmmbuild, "--rna", "--informat", "afa", str(profile), str(query)],
                   stdout=subprocess.DEVNULL, check=True)
    subprocess.run([hmmalign, "--outformat", "A2M", "-o", str(aligned), str(profile), str(sequences)],
                   check=True)
    entries = aligned.read_text(encoding="ascii").split(">")[1:]
    rows = {}
    for entry in entries:
        identifier, *lines = entry.splitlines()
        rows[identifier.split()[0]] = "".join(lines).replace(".", "")
    # AF3 treats alignments differing only in insertions as duplicates.
    remove_insertions = str.maketrans("", "", string.ascii_lowercase)
    seen = {sequence}
    lines = [">query", sequence]
    for index, (_, _, name, _) in enumerate(hits):
        alignment = rows[f"hit_{index}"]
        key = alignment.translate(remove_insertions)
        if len(key) != len(sequence):
            raise ValueError(f"Invalid RNA alignment width for {name}")
        if key not in seen:
            seen.add(key)
            lines.extend([f">{name}", alignment])
    return "\n".join(lines) + "\n"


def find_binary(name):
    binary = os.environ.get(f"{name.upper()}_BINARY_PATH") or shutil.which(name)
    if not binary:
        raise FileNotFoundError(f"{name} is missing from the loaded AF3 environment")
    return binary


def a3m(sequence, hits, deduplicate_sequences):
    lines = [">query", sequence]
    seen = set()
    for name, description, alignment in hits:
        key = alignment if deduplicate_sequences else name
        if key not in seen:
            seen.add(key)
            lines.extend([f">{name} {description}".rstrip(), alignment])
    return "\n".join(lines) + "\n"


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


def prepare_sharded_msa(args, parser):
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
    data = json.loads(args.input.read_text(encoding="utf-8"))
    cache = {}
    rna_cache = {}
    with tempfile.TemporaryDirectory(prefix="af3-shards-") as temp:
        for item in data["sequences"]:
            rna = item.get("rna")
            if rna is not None and rna.get("unpairedMsa") is None and not rna.get("unpairedMsaPath"):
                sequence = rna["sequence"]
                if sequence not in rna_cache:
                    with tempfile.TemporaryDirectory(dir=temp) as directory:
                        work = Path(directory)
                        query = work / "query.fa"
                        query.write_text(f">query\n{sequence}\n", encoding="ascii")
                        rna_cache[sequence] = prepare_rna_msa(args, query, sequence, work)
                rna["unpairedMsa"] = rna_cache[sequence]
            protein = item.get("protein")
            if protein is None:
                continue
            if any(
                protein.get(field) is not None or protein.get(f"{field}Path")
                for field in ("unpairedMsa", "pairedMsa")
            ):
                continue
            sequence = protein["sequence"]
            if sequence not in cache:
                with tempfile.TemporaryDirectory(dir=temp) as directory:
                    work = Path(directory)
                    query = work / "query.fa"
                    query.write_text(f">query\n{sequence}\n", encoding="ascii")
                    # This search runs before template search. The native binary inherits the
                    # two-socket affinity without the MPI wrapper's taskset loop.
                    binary = shutil.which("jackhmmer") if full_node else None
                    binary = binary or find_binary("jackhmmer")
                    unpaired = []
                    for name in UNPAIRED:
                        unpaired.extend(search_database(args, binary, query, sequence, work, name))
                    paired = search_database(args, binary, query, sequence, work, UNIPROT)
                    cache[sequence] = a3m(sequence, unpaired, True), a3m(sequence, paired, False)
            protein["unpairedMsa"], protein["pairedMsa"] = cache[sequence]
    if not cache and not rna_cache:
        parser.error("no protein or RNA chains with automatic MSA search")
    return data


def process_with_custom_templates(data_pipeline, fold_input):
    from alphafold3.common.folding_input import ProteinChain

    def with_templates(chain, templates):
        return ProteinChain(
            id=chain.id,
            sequence=chain.to_dict()["protein"]["sequence"],
            ptms=chain.ptms,
            unpaired_msa=chain.unpaired_msa,
            paired_msa=chain.paired_msa,
            templates=templates,
        )

    custom_templates = {
        chain.id: chain.templates
        for chain in fold_input.protein_chains
        if chain.templates and chain.unpaired_msa is None and chain.paired_msa is None
    }
    if not custom_templates:
        return data_pipeline.process(fold_input)

    # An empty list lets AF3 fill MSAs without searching for replacement templates.
    chains = [
        with_templates(chain, []) if chain.id in custom_templates else chain
        for chain in fold_input.chains
    ]
    result = data_pipeline.process(replace(fold_input, chains=chains))
    return replace(result, chains=[
        with_templates(chain, custom_templates[chain.id])
        if chain.id in custom_templates else chain
        for chain in result.chains
    ])


def prepare_data_pipeline(args, parser, prepared_data):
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
    if prepared_data is None:
        fold_input, = folding_input.load_fold_inputs_from_path(args.input)
    else:
        fold_input = folding_input.Input.from_json(json.dumps(prepared_data), args.input)
    result = process_with_custom_templates(pipeline.DataPipeline(config), fold_input)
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

    prepared_data = prepare_sharded_msa(args, parser) if args.shards is not None else None
    prepare_data_pipeline(args, parser, prepared_data)


if __name__ == "__main__":
    main()
