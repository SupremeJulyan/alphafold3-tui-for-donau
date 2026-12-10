"""Build alphafold3 dialect JSON from JobSpec; import Server JSON."""

from __future__ import annotations

import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

from af3_tui.backend.chemistry import ensure_ids, validate_chemistry, read_input_text, validate_execution_compatibility
from af3_tui.backend.models import (
    EntitySpec,
    EntityType,
    JobSpec,
    NucleicAcidModification,
    chain_ids,
    copies_error,
    sequence_error,
)


def _build_nucleic_acid_modifications(entity: EntitySpec) -> List[Dict[str, Any]]:
    modifications: List[Dict[str, Any]] = []
    for item in entity.modifications:
        if not isinstance(item, NucleicAcidModification):
            raise ValueError("DNA/RNA entities require base modifications")
        modifications.append(
            {"modificationType": item.modification_type, "basePosition": item.base_position}
        )
    return modifications


def _msa_fields(value: Optional[str], path: Optional[str], field: str) -> Dict[str, str]:
    if value is not None:
        return {field: value}
    if path:
        return {f"{field}Path": str(Path(path).expanduser().resolve())}
    return {}


def build_af3_dict(spec: JobSpec) -> Dict[str, Any]:
    """Serialize JobSpec to alphafold3 input dict (no MSA unless provided)."""
    if not spec.entities:
        raise ValueError("Job has no entities")
    user_ccd = validate_chemistry(spec)
    model_seeds = list(spec.model_seeds)
    if not model_seeds:
        model_seeds = [random.randint(1, 2**31 - 1)]

    sequences: List[Dict[str, Any]] = []

    for ent in spec.entities:
        ids = ent.ids
        chain_id: Union[str, List[str]] = ids[0] if len(ids) == 1 else ids

        if ent.entity_type == EntityType.PROTEIN:
            if len(ent.sequence) < 1:
                raise ValueError("Protein sequence is empty")
            body: Dict[str, Any] = {
                "id": chain_id,
                "sequence": ent.sequence,
            }
            body.update(_msa_fields(ent.unpaired_msa, ent.unpaired_msa_path, "unpairedMsa"))
            body.update(_msa_fields(ent.paired_msa, ent.paired_msa_path, "pairedMsa"))
            if ent.modifications:
                body["modifications"] = [
                    {"ptmType": item.ptm_type, "ptmPosition": item.ptm_position}
                    for item in ent.modifications
                ]
            if ent.templates is not None:
                templates = []
                for template in ent.templates:
                    item: Dict[str, Any] = {
                        "queryIndices": template.query_indices,
                        "templateIndices": template.template_indices,
                    }
                    if template.mmcif is not None:
                        item["mmcif"] = template.mmcif
                    elif template.mmcif_path is not None:
                        item["mmcifPath"] = template.mmcif_path
                    else:
                        raise ValueError("Template needs mmCIF content or a file path")
                    templates.append(item)
                body["templates"] = templates
            sequences.append({"protein": body})

        elif ent.entity_type == EntityType.DNA:
            if not ent.sequence:
                raise ValueError("DNA sequence is empty")
            body = {"id": chain_id, "sequence": ent.sequence}
            if ent.modifications:
                body["modifications"] = _build_nucleic_acid_modifications(ent)
            sequences.append({"dna": body})

        elif ent.entity_type == EntityType.RNA:
            if not ent.sequence:
                raise ValueError("RNA sequence is empty")
            body = {"id": chain_id, "sequence": ent.sequence}
            if ent.modifications:
                body["modifications"] = _build_nucleic_acid_modifications(ent)
            body.update(_msa_fields(ent.unpaired_msa, ent.unpaired_msa_path, "unpairedMsa"))
            sequences.append({"rna": body})

        elif ent.entity_type in (EntityType.LIGAND, EntityType.CCD_CODE):
            body = {"id": chain_id}
            if ent.smiles:
                body["smiles"] = ent.smiles
            elif ent.component_codes:
                body["ccdCodes"] = ent.component_codes
            else:
                raise ValueError("Ligand needs CCD code or SMILES")
            sequences.append({"ligand": body})

        elif ent.entity_type == EntityType.ION:
            if not ent.ccd_code:
                raise ValueError("Ion needs a CCD code (e.g. MG)")
            body = {"id": chain_id, "ccdCodes": [ent.ccd_code]}
            sequences.append({"ligand": body})

        else:
            raise ValueError(f"Unknown entity type: {ent.entity_type}")

    for item, entity in zip(sequences, spec.entities):
        if entity.description is not None:
            next(iter(item.values()))["description"] = entity.description
    version = spec.version
    if any(e.description is not None for e in spec.entities):
        version = max(version, 4)
    if any(
        template.mmcif_path
        for entity in spec.entities
        for template in (entity.templates or [])
    ):
        version = max(version, 2)
    if any(
        key in entity
        for item in sequences
        for entity in item.values()
        for key in ("unpairedMsaPath", "pairedMsaPath")
    ):
        version = max(version, 2)
    result = {
        "name": spec.name,
        "modelSeeds": model_seeds,
        "sequences": sequences,
        "dialect": spec.dialect,
        "version": version,
    }
    if spec.bonded_atom_pairs:
        result["bondedAtomPairs"] = [[list(atom) for atom in bond] for bond in spec.bonded_atom_pairs]
    if user_ccd:
        result["userCCD"] = user_ccd
    return result


def write_af3_json(spec: JobSpec, path: Path, *, target_script: Optional[str] = None, preparation: bool = False) -> Path:
    data = build_af3_dict(spec)
    # Conversion belongs at the execution boundary, not in the general JSON codec.
    # The shared search pipeline uses the HW parser and does not need descriptions.
    if preparation:
        for item in data["sequences"]:
            next(iter(item.values())).pop("description", None)
        data["version"] = min(data["version"], 2)
    elif target_script is not None:
        validate_execution_compatibility(spec, script=target_script)
        if target_script == "hw":
            data["version"] = min(data["version"], 2)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
        f.write("\n")
    return path


def _server_entity_to_specs(item: Dict[str, Any]) -> List[EntitySpec]:
    """Convert one alphafoldserver sequence entry to EntitySpec list."""
    if "proteinChain" in item:
        pc = item["proteinChain"]
        modifications = [
            {
                "ptm_type": str(modification["ptmType"]).removeprefix("CCD_"),
                "ptm_position": int(
                    modification.get("ptmPosition", modification.get("position"))
                ),
            }
            for modification in pc.get("modifications") or []
        ]
        raw_templates = pc.get("templates") or []
        templates = [
            {
                "mmcif": template["mmcif"],
                "query_indices": template["queryIndices"],
                "template_indices": template["templateIndices"],
            }
            for template in raw_templates
        ]
        if not templates and pc.get("useStructureTemplate") is not False:
            templates = None
        return [
            EntitySpec(
                entity_type=EntityType.PROTEIN,
                sequence=pc.get("sequence", ""),
                copies=int(pc.get("count", 1)),
                unpaired_msa=pc.get("unpairedMsa"),
                paired_msa=(
                    pc.get("pairedMsa")
                    if pc.get("pairedMsa") is not None
                    else ("" if pc.get("unpairedMsa") is not None else None)
                ),
                modifications=modifications,
                templates=templates,
            )
        ]
    if "dnaSequence" in item:
        d = item["dnaSequence"]
        return [
            EntitySpec(
                entity_type=EntityType.DNA,
                sequence=d.get("sequence", ""),
                copies=int(d.get("count", 1)),
                modifications=[
                    {
                        "modification_type": modification["modificationType"],
                        "base_position": int(modification["basePosition"]),
                    }
                    for modification in d.get("modifications") or []
                ],
            )
        ]
    if "rnaSequence" in item:
        r = item["rnaSequence"]
        return [
            EntitySpec(
                entity_type=EntityType.RNA,
                sequence=r.get("sequence", ""),
                copies=int(r.get("count", 1)),
                modifications=[
                    {
                        "modification_type": modification["modificationType"],
                        "base_position": int(modification["basePosition"]),
                    }
                    for modification in r.get("modifications") or []
                ],
            )
        ]
    if "ligand" in item:
        lig = item["ligand"]
        code = str(lig.get("ligand", "")).replace("CCD_", "")
        return [
            EntitySpec(
                entity_type=EntityType.LIGAND,
                ccd_code=code,
                copies=int(lig.get("count", 1)),
            )
        ]
    if "ion" in item:
        ion = item["ion"]
        return [
            EntitySpec(
                entity_type=EntityType.ION,
                ccd_code=str(ion.get("ion", "")).upper(),
                copies=int(ion.get("count", 1)),
            )
        ]
    raise ValueError(f"Unsupported Server entity keys: {list(item.keys())}")


def import_server_job(data: Union[Dict[str, Any], List[Any]]) -> JobSpec:
    """Convert alphafoldserver JSON (dict or top-level list) to JobSpec."""
    if isinstance(data, list):
        if not data:
            raise ValueError("Empty Server JSON list")
        if len(data) > 1:
            # Take first job; caller can split later
            data = data[0]
        else:
            data = data[0]
    if not isinstance(data, dict):
        raise ValueError("Server JSON job must be an object")

    name = str(data.get("name") or "imported_job")
    seeds_raw = data.get("modelSeeds") or []
    seeds: List[int] = []
    for s in seeds_raw:
        seeds.append(int(s))
    if not seeds:
        seeds = [random.randint(1, 2**31 - 1)]

    entities: List[EntitySpec] = []
    for item in data.get("sequences") or []:
        entities.extend(_server_entity_to_specs(item))

    return JobSpec(
        name=name,
        entities=entities,
        model_seeds=seeds,
        dialect="alphafold3",
        version=1,
    )


def _resolve_import_paths(job: JobSpec, source_path: Path) -> JobSpec:
    if job.user_ccd_path:
        if job.user_ccd is not None:
            raise ValueError("Choose userCCD or userCCDPath, not both")
        path = Path(job.user_ccd_path).expanduser()
        job.user_ccd = read_input_text(path if path.is_absolute() else source_path.parent / path)
        job.user_ccd_path = None
    ensure_ids(job)
    _resolve_import_template_paths(job, source_path)
    for entity in job.entities:
        for attr in ("unpaired_msa_path", "paired_msa_path"):
            value = getattr(entity, attr)
            if value:
                path = Path(value).expanduser()
                setattr(entity, attr, str((source_path.parent / path).resolve()))
    return job


def import_any_json(path: Path) -> JobSpec:
    """Load AF3 or Server JSON file into JobSpec."""
    path = Path(path).expanduser().resolve()
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)

    if isinstance(data, list):
        return import_server_job(data)

    if isinstance(data, dict) and data.get("dialect") == "alphafoldserver":
        return import_server_job(data)

    if isinstance(data, dict) and (
        data.get("dialect") == "alphafold3" or "sequences" in data
    ):
        return _resolve_import_paths(_af3_dict_to_jobspec(data), path)

    # Heuristic: top-level list already handled; bare server object without dialect
    if isinstance(data, dict) and any(
        k in str(data.get("sequences", [{}])[0]) if data.get("sequences") else False
        for k in ()
    ):
        return import_server_job(data)

    if isinstance(data, dict) and data.get("sequences"):
        first = data["sequences"][0]
        if any(k in first for k in ("proteinChain", "dnaSequence", "rnaSequence")):
            return import_server_job(data)
        return _resolve_import_paths(_af3_dict_to_jobspec(data), path)

    raise ValueError(f"Unrecognized JSON format: {path}")


MAX_BULK_JOBS = 100


@dataclass(frozen=True)
class BulkJob:
    """One entry of a multi-job upload; invalid entries keep their error text."""

    index: int
    job: Optional[JobSpec] = None
    error: Optional[str] = None

    @property
    def ok(self) -> bool:
        return self.job is not None


def _job_from_bulk_item(item: Any) -> JobSpec:
    if not isinstance(item, dict):
        raise ValueError("Job must be a JSON object")
    sequences = item.get("sequences") or []
    first = sequences[0] if sequences else {}
    if item.get("dialect") == "alphafoldserver" or any(
        key in first for key in ("proteinChain", "dnaSequence", "rnaSequence")
    ):
        return import_server_job(item)
    return _af3_dict_to_jobspec(item)


def _bulk_job_error(job: JobSpec) -> Optional[str]:
    if not job.entities:
        return "Job has no entities"
    for entity in job.entities:
        if entity.entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA):
            message = sequence_error(entity.entity_type, entity.sequence)
            if message:
                return message
        message = copies_error(entity.copies, entity.entity_type)
        if message:
            return message
    try:
        build_af3_dict(job)
    except ValueError as exc:
        return str(exc)
    return None


def _bulk_item_dialect(item: Any) -> Optional[str]:
    if not isinstance(item, dict):
        return None
    sequences = item.get("sequences") or []
    first = sequences[0] if sequences else {}
    if item.get("dialect") == "alphafoldserver" or any(
        key in first for key in ("proteinChain", "dnaSequence", "rnaSequence")
    ):
        return "alphafoldserver"
    if item.get("dialect") == "alphafold3" or any(
        key in first for key in ("protein", "dna", "rna", "ligand")
    ):
        return "alphafold3"
    return None


def _resolve_import_template_paths(job: JobSpec, source_path: Path) -> None:
    """Embed template files referenced by an imported JSON in the job spec."""
    for entity in job.entities:
        for index, template in enumerate(entity.templates or []):
            if template.mmcif is not None or not template.mmcif_path:
                continue
            referenced = Path(template.mmcif_path).expanduser()
            candidates = (
                [referenced]
                if referenced.is_absolute()
                else [Path.cwd() / referenced, source_path.parent / referenced]
            )
            candidates.append(source_path.parent / referenced.name)
            seen = set()
            resolved = None
            for candidate in candidates:
                key = str(candidate)
                if key in seen:
                    continue
                seen.add(key)
                if candidate.is_file():
                    resolved = candidate
                    break
            if resolved is None:
                raise ValueError(
                    f"Template mmCIF file could not be found for imported JSON: "
                    f"{template.mmcif_path}"
                )
            entity.templates[index] = template.model_copy(
                update={"mmcif": read_input_text(resolved), "mmcif_path": None}
            )


def load_jobs_json(
    path: Path, *, expected_dialect: Optional[str] = None
) -> List[BulkJob]:
    """Parse jobs and optionally enforce the selected JSON dialect."""
    path = Path(path).expanduser().resolve()
    with path.open("r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict):
        if isinstance(data.get("jobs"), list) and not data.get("name"):
            items = data["jobs"]
        else:
            items = [data]
    elif isinstance(data, list):
        items = data
    else:
        raise ValueError("Top-level JSON must be an object or a list of jobs")
    if not items:
        raise ValueError("No job entries available for import.")
    if len(items) > MAX_BULK_JOBS:
        raise ValueError(f"Too many jobs: {len(items)} (maximum {MAX_BULK_JOBS})")

    results: List[BulkJob] = []
    for index, item in enumerate(items, start=1):
        job: Optional[JobSpec] = None
        try:
            if expected_dialect and _bulk_item_dialect(item) != expected_dialect:
                actual = _bulk_item_dialect(item) or "an unrecognized"
                raise ValueError(
                    f"Selected {expected_dialect} format, but job {index} uses {actual} format"
                )
            job = _job_from_bulk_item(item)
            _resolve_import_paths(job, path)
            raw_name = item.get("name") if isinstance(item, dict) else None
            if not raw_name:
                job.name = f"imported_job_{index}"
            message = _bulk_job_error(job)
        except Exception as exc:  # one bad job must not abort the whole batch
            message = str(exc) or exc.__class__.__name__
        results.append(
            BulkJob(index=index, job=job if not message else None, error=message)
        )
    return results


def _af3_dict_to_jobspec(data: Dict[str, Any]) -> JobSpec:
    if data.get("dialect", "alphafold3") != "alphafold3":
        raise ValueError("Unsupported AF3 dialect")
    if "version" in data and (type(data["version"]) is not int or data["version"] not in (1, 2, 3, 4)):
        raise ValueError("Unsupported AF3 input version")
    allowed = {"name", "modelSeeds", "sequences", "dialect", "version", "bondedAtomPairs", "userCCD", "userCCDPath"}
    if set(data) - allowed:
        raise ValueError("Unsupported AF3 fields: " + ", ".join(sorted(set(data) - allowed)))
    entity_keys = {
        "protein": {"id", "sequence", "description", "modifications", "unpairedMsa", "unpairedMsaPath", "pairedMsa", "pairedMsaPath", "templates"},
        "rna": {"id", "sequence", "description", "modifications", "unpairedMsa", "unpairedMsaPath"},
        "dna": {"id", "sequence", "description", "modifications"},
        "ligand": {"id", "description", "ccdCodes", "smiles"},
    }
    entities: List[EntitySpec] = []
    for item in data.get("sequences") or []:
        if len(item) != 1:
            raise ValueError("Each sequence must contain exactly one entity type")
        kind, body = next(iter(item.items()))
        if kind not in entity_keys or set(body) - entity_keys[kind]:
            raise ValueError("Unsupported entity fields: " + str(list(body)))
        if kind == "ligand" and "ccdCodes" in body:
            codes = body["ccdCodes"]
            if not isinstance(codes, list) or not codes or any(not isinstance(code, str) or not code for code in codes):
                raise ValueError("ccdCodes must be a non-empty list of component IDs")
        if kind == "ligand" and body.get("ccdCodes") is not None and body.get("smiles") is not None:
            raise ValueError("Choose CCD components or SMILES, not both")
        for content, path in (("unpairedMsa", "unpairedMsaPath"), ("pairedMsa", "pairedMsaPath")):
            if body.get(content) is not None and body.get(path):
                raise ValueError("Choose " + content + " or " + path + ", not both")
        for modification in body.get("modifications") or []:
            allowed_mod = {"ptmType", "ptmPosition"} if kind == "protein" else {"modificationType", "basePosition"}
            if set(modification) - allowed_mod:
                raise ValueError("Unsupported modification fields")
        for template in body.get("templates") or []:
            if template.get("mmcif") is not None and template.get("mmcifPath"):
                raise ValueError("Choose mmcif or mmcifPath, not both")
            if set(template) - {"mmcif", "mmcifPath", "queryIndices", "templateIndices"}:
                raise ValueError("Unsupported template fields")
        if "protein" in item:
            p = item["protein"]
            ids = p.get("id")
            copies = len(ids) if isinstance(ids, list) else 1
            entities.append(
                EntitySpec(
                    entity_type=EntityType.PROTEIN,
                    sequence=p.get("sequence", ""),
                    copies=copies,
                    unpaired_msa=p.get("unpairedMsa"),
                    paired_msa=p.get("pairedMsa"),
                    unpaired_msa_path=p.get("unpairedMsaPath"),
                    paired_msa_path=p.get("pairedMsaPath"),
                    modifications=[
                        {
                            "ptm_type": modification["ptmType"],
                            "ptm_position": int(modification["ptmPosition"]),
                        }
                        for modification in p.get("modifications") or []
                    ],
                    templates=(
                        [
                            {
                                "mmcif": template.get("mmcif"),
                                "mmcif_path": template.get("mmcifPath"),
                                "query_indices": template.get("queryIndices") or [],
                                "template_indices": template.get("templateIndices") or [],
                            }
                            for template in p.get("templates")
                        ]
                        if p.get("templates") is not None
                        else None
                    ),
                )
            )
        elif "dna" in item:
            d = item["dna"]
            ids = d.get("id")
            copies = len(ids) if isinstance(ids, list) else 1
            entities.append(
                EntitySpec(
                    entity_type=EntityType.DNA,
                    sequence=d.get("sequence", ""),
                    copies=copies,
                    modifications=[
                        {
                            "modification_type": modification["modificationType"],
                            "base_position": int(modification["basePosition"]),
                        }
                        for modification in d.get("modifications") or []
                    ],
                )
            )
        elif "rna" in item:
            r = item["rna"]
            ids = r.get("id")
            copies = len(ids) if isinstance(ids, list) else 1
            entities.append(
                EntitySpec(
                    entity_type=EntityType.RNA,
                    sequence=r.get("sequence", ""),
                    copies=copies,
                    unpaired_msa=r.get("unpairedMsa"),
                    unpaired_msa_path=r.get("unpairedMsaPath"),
                    modifications=[
                        {
                            "modification_type": modification["modificationType"],
                            "base_position": int(modification["basePosition"]),
                        }
                        for modification in r.get("modifications") or []
                    ],
                )
            )
        elif "ligand" in item:
            lig = item["ligand"]
            ids = lig.get("id")
            copies = len(ids) if isinstance(ids, list) else 1
            ccd = ""
            smiles = ""
            codes = lig.get("ccdCodes") or []
            if codes:
                ccd = codes[0]
            if lig.get("smiles"):
                smiles = lig["smiles"]
            # Treat single-atom-ish common ions as ion entity for UI
            ion_set = {"MG", "ZN", "CL", "CA", "NA", "MN", "K", "FE", "CU", "CO"}
            if ccd.upper() in ion_set and not smiles:
                entities.append(
                    EntitySpec(
                        entity_type=EntityType.ION,
                        ccd_code=ccd,
                        copies=copies,
                    )
                )
            else:
                entities.append(
                    EntitySpec(
                        entity_type=EntityType.LIGAND,
                        ccd_code=ccd,
                        smiles=smiles,
                        copies=copies,
                    )
                )
        else:
            raise ValueError(f"Unsupported AF3 sequence entry: {item.keys()}")

    for item, entity in zip(data.get("sequences") or [], entities):
        body = next(iter(item.values()))
        ids = body.get("id")
        entity.ids = ids if isinstance(ids, list) else ([ids] if ids else [])
        entity.description = body.get("description")
        if "ligand" in item:
            entity.ccd_codes = list(body.get("ccdCodes") or [])
            if len(entity.ccd_codes) > 1:
                entity.entity_type = EntityType.LIGAND
    seeds = [int(s) for s in (data.get("modelSeeds") or [1])]
    return JobSpec(
        name=str(data.get("name") or "imported"),
        entities=entities,
        model_seeds=seeds,
        dialect=str(data.get("dialect") or "alphafold3"),
        version=int(data.get("version") or 1),
        bonded_atom_pairs=data.get("bondedAtomPairs") or [],
        user_ccd=data.get("userCCD"),
        user_ccd_path=data.get("userCCDPath"),
    )


def parse_fasta(text: str) -> List[tuple]:
    """Return list of (header, sequence) from FASTA text. Bare sequence => one entry."""
    text = text.strip()
    if not text:
        return []
    if not text.startswith(">"):
        seq = "".join(text.split())
        return [("seq", seq)]
    entries: List[tuple] = []
    header = "seq"
    chunks: List[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith(">"):
            if chunks:
                entries.append((header, "".join(chunks)))
            header = line[1:].strip() or "seq"
            chunks = []
        else:
            chunks.append("".join(line.split()))
    if chunks:
        entries.append((header, "".join(chunks)))
    return entries


def guess_polymer_type(sequence: str) -> EntityType:
    s = sequence.upper()
    dna = set("ACGT")
    rna = set("ACGU")
    aa = set("ACDEFGHIKLMNPQRSTVWY")
    chars = set(s)
    if chars and chars <= dna and "U" not in chars:
        # Could still be protein with only ACGT — prefer protein if long atypical
        if chars <= dna and len(s) >= 4 and all(c in dna for c in s):
            # Heuristic: if only ACGT and no other AA letters, treat as DNA
            if chars <= dna:
                return EntityType.DNA
    if chars and chars <= rna and "T" not in chars and "U" in chars:
        return EntityType.RNA
    if chars and chars <= aa:
        return EntityType.PROTEIN
    return EntityType.PROTEIN
