"""Build AlphaFold Server-style result archives from local AF3 outputs."""

from __future__ import annotations

import csv
import json
import re
import zipfile
from pathlib import Path
from typing import Any


_SAMPLE_RE = re.compile(r"^seed-(\d+)_sample-(\d+)$")


def _safe_job_name(name: str) -> str:
    value = re.sub(r"[^\w.-]+", "_", name.strip(), flags=re.UNICODE).strip("_.")
    return value[:100] or "af3_job"


def _chain_text(chain_ids: Any) -> str:
    if isinstance(chain_ids, list):
        return ",".join(str(chain_id) for chain_id in chain_ids)
    return str(chain_ids or "A")


def _ranked_sample_dirs(output_dir: Path) -> list[Path]:
    samples: dict[tuple[int, int], Path] = {}
    for path in output_dir.glob("seed-*_sample-*"):
        match = _SAMPLE_RE.match(path.name)
        if path.is_dir() and match:
            samples[(int(match.group(1)), int(match.group(2)))] = path

    ranking_file = output_dir / "ranking_scores.csv"
    ranked: list[tuple[float, Path]] = []
    if ranking_file.is_file():
        with ranking_file.open(newline="", encoding="utf-8") as handle:
            for row in csv.DictReader(handle):
                seed_match = re.search(r"\d+", str(row.get("seed", "")))
                sample_match = re.search(r"\d+", str(row.get("sample", "")))
                if not seed_match or not sample_match:
                    continue
                sample_dir = samples.get(
                    (int(seed_match.group()), int(sample_match.group()))
                )
                try:
                    score = float(row.get("ranking_score", ""))
                except (TypeError, ValueError):
                    continue
                if sample_dir is not None:
                    ranked.append((score, sample_dir))
    if ranked:
        return [path for _, path in sorted(ranked, key=lambda item: item[0], reverse=True)]
    return [samples[key] for key in sorted(samples)]


def _server_job_request(meta: dict[str, Any], job_name: str) -> dict[str, Any]:
    spec = meta.get("spec") or {}
    sequences = []
    flags = meta.get("resolved_flags", spec.get("flag_overrides")) or {}
    max_template_date = flags.get("max_template_date")

    for entity in spec.get("entities") or []:
        entity_type = str(entity.get("entity_type") or "")
        count = int(entity.get("copies", 1))
        sequence = str(entity.get("sequence") or "")
        if entity_type == "protein":
            body: dict[str, Any] = {"sequence": sequence, "count": count}
            if max_template_date:
                body["maxTemplateDate"] = str(max_template_date)
            if entity.get("unpaired_msa") is not None:
                body["unpairedMsa"] = entity["unpaired_msa"]
            if entity.get("paired_msa") is not None:
                body["pairedMsa"] = entity["paired_msa"]
            modifications = entity.get("modifications") or []
            if modifications:
                body["modifications"] = [
                    {
                        "ptmType": item["ptm_type"],
                        "ptmPosition": int(item["ptm_position"]),
                    }
                    for item in modifications
                    if "ptm_type" in item
                ]
            templates = []
            for template in entity.get("templates") or []:
                mmcif = template.get("mmcif")
                mmcif_path = template.get("mmcif_path")
                if mmcif is None and mmcif_path:
                    path = Path(mmcif_path).expanduser()
                    if not path.is_file():
                        raise FileNotFoundError(f"Template mmCIF is unavailable: {path}")
                    mmcif = path.read_text(encoding="utf-8")
                if not mmcif:
                    raise ValueError("A custom template is missing its mmCIF content")
                templates.append(
                    {
                        "mmcif": mmcif,
                        "queryIndices": template.get("query_indices") or [],
                        "templateIndices": template.get("template_indices") or [],
                    }
                )
            if entity.get("templates") == []:
                body["useStructureTemplate"] = False
            elif templates:
                body["templates"] = templates
            sequences.append({"proteinChain": body})
        elif entity_type in {"dna", "rna"}:
            body = {"sequence": sequence, "count": count}
            modifications = entity.get("modifications") or []
            if modifications:
                body["modifications"] = [
                    {
                        "modificationType": item["modification_type"],
                        "basePosition": int(item["base_position"]),
                    }
                    for item in modifications
                    if "modification_type" in item
                ]
            key = "dnaSequence" if entity_type == "dna" else "rnaSequence"
            sequences.append({key: body})
        elif entity_type in {"ligand", "ccd_code"}:
            body = {"count": count}
            if entity.get("smiles"):
                body["smiles"] = entity["smiles"]
            elif entity.get("ccd_code"):
                body["ligand"] = f"CCD_{entity['ccd_code']}"
            else:
                raise ValueError("A ligand is missing its CCD code or SMILES")
            sequences.append({"ligand": body})
        elif entity_type == "ion":
            code = str(entity.get("ccd_code") or "").upper()
            if not code:
                raise ValueError("An ion is missing its CCD code")
            sequences.append({"ion": {"ion": code, "count": count}})
        else:
            raise ValueError(f"Unsupported entity type in saved job: {entity_type}")

    seeds = [str(seed) for seed in spec.get("model_seeds") or []]
    return {
        "name": str(spec.get("name") or job_name),
        "modelSeeds": seeds,
        "sequences": sequences,
        "dialect": "alphafoldserver",
        "version": 1,
    }


def _add_auxiliary_inputs(
    archive: zipfile.ZipFile, data_path: Path, job_prefix: str
) -> None:
    try:
        data = json.loads(data_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return
    template_files: list[tuple[str, str]] = []

    for entry in data.get("sequences") or []:
        protein = entry.get("protein") if isinstance(entry, dict) else None
        if not isinstance(protein, dict):
            continue
        chains = _chain_text(protein.get("id"))
        for msa_key, suffix in (
            ("unpairedMsa", "unpaired"),
            ("pairedMsa", "paired"),
        ):
            msa = protein.get(msa_key)
            if isinstance(msa, str) and msa:
                archive.writestr(
                    f"{job_prefix}_{suffix}_msa_chains_{chains}.a3m", msa
                )

        mappings = []
        for index, template in enumerate(protein.get("templates") or [], start=1):
            if not isinstance(template, dict):
                continue
            mmcif = template.get("mmcif")
            mmcif_path = template.get("mmcifPath")
            if not isinstance(mmcif, str) and mmcif_path:
                path = Path(mmcif_path).expanduser()
                if path.is_file():
                    mmcif = path.read_text(encoding="utf-8")
            if not isinstance(mmcif, str) or not mmcif:
                continue
            filename = (
                f"{job_prefix}_template_hit_{index}_chains_{chains}.cif"
            )
            template_files.append((f"templates/{filename}", mmcif))
            mappings.append(
                {
                    "name": filename,
                    "queryIndices": template.get("queryIndices") or [],
                    "templateIndices": template.get("templateIndices") or [],
                }
            )
        if mappings:
            mapping_name = (
                f"{job_prefix}_template_hits_chains_{chains}_query_to_hit.json"
            )
            template_files.append(
                (
                    f"templates/{mapping_name}",
                    json.dumps(mappings, indent=2) + "\n",
                )
            )

    for archive_name, content in template_files:
        archive.writestr(archive_name, content)


def export_output_directory(job_dir: Path, meta: dict[str, Any]) -> Path:
    """Return the stored output directory eligible for ZIP export."""
    job_dir = job_dir.resolve()
    output_root = Path((meta.get("paths") or {}).get("output") or job_dir / "output")
    if not output_root.is_absolute():
        output_root = job_dir / output_root
    output_root = output_root.resolve()
    if not output_root.is_relative_to(job_dir):
        raise ValueError("Output directory is outside the stored job directory")

    if not output_root.is_dir():
        raise FileNotFoundError(f"Output directory does not exist: {output_root}")
    return output_root


def export_server_archive(job_dir: Path, meta: dict[str, Any]) -> Path:
    """Create a flat AlphaFold Server-style ZIP for a completed AF3 job."""
    job_dir = job_dir.resolve()
    output_root = export_output_directory(job_dir, meta)

    data_paths = sorted(output_root.rglob("*_data.json"))
    if not data_paths:
        raise FileNotFoundError("No AF3 job data JSON was found in the output directory")
    data_path = data_paths[-1]
    output_dir = data_path.parent
    sample_dirs = _ranked_sample_dirs(output_dir)
    if not sample_dirs:
        raise FileNotFoundError("No ranked inference samples were found")

    job_name = _safe_job_name(str(meta.get("name") or job_dir.name))
    job_prefix = f"fold_{job_name}"
    archive_path = job_dir / f"{job_prefix}.zip"
    temporary_path = archive_path.with_suffix(".zip.tmp")
    request = _server_job_request(meta, job_name)
    terms = next(output_root.rglob("TERMS_OF_USE.md"), None)
    if terms is None:
        raise FileNotFoundError("TERMS_OF_USE.md is missing from the AF3 output")

    try:
        with zipfile.ZipFile(
            temporary_path, "w", compression=zipfile.ZIP_DEFLATED
        ) as archive:
            for rank, sample_dir in enumerate(sample_dirs):
                expected = (
                    ("model.cif", f"{job_prefix}_model_{rank}.cif"),
                    (
                        "summary_confidences.json",
                        f"{job_prefix}_summary_confidences_{rank}.json",
                    ),
                    (
                        "confidences.json",
                        f"{job_prefix}_full_data_{rank}.json",
                    ),
                )
                for source_name, archive_name in expected:
                    source = sample_dir / source_name
                    if not source.is_file():
                        raise FileNotFoundError(
                            f"Missing inference output: {source}"
                        )
                    archive.write(source, archive_name)
            archive.writestr(
                f"{job_prefix}_job_request.json",
                json.dumps(request, indent=2) + "\n",
            )
            archive.write(terms, "terms_of_use.md")
            _add_auxiliary_inputs(archive, data_path, job_prefix)
        temporary_path.replace(archive_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    return archive_path



def export_job_archive(job_dir: Path, meta: dict[str, Any]) -> Path:
    """Export complete results in Server format, or archive available output as-is."""
    job_dir = job_dir.resolve()
    output_root = export_output_directory(job_dir, meta)
    try:
        return export_server_archive(job_dir, meta)
    except (FileNotFoundError, ValueError, KeyError, TypeError):
        # Failed/preparation jobs need not have data JSON, samples, or terms yet.
        pass
    job_name = _safe_job_name(str(meta.get("name") or job_dir.name))
    archive_path = job_dir / f"fold_{job_name}.zip"
    temporary_path = archive_path.with_suffix(".zip.tmp")
    try:
        with zipfile.ZipFile(temporary_path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            archive.write(output_root, "output/")
            for source in sorted(output_root.rglob("*")):
                # Avoid following links outside output or including the ZIP itself.
                if source.is_symlink() or source.resolve() in (archive_path, temporary_path):
                    continue
                archive.write(source, str(Path("output") / source.relative_to(output_root)))
        temporary_path.replace(archive_path)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise
    return archive_path
