"""Job and entity models shared by TUI and submitter."""

from __future__ import annotations

import re
import string
from enum import Enum
from typing import Any, Dict, List, Literal, Optional, Union

from pydantic import BaseModel, Field, StrictInt, field_validator, model_validator


def job_name_error(name: str) -> Optional[str]:
    """Check a single filename component used for the job's input JSON."""
    if not name or not name.strip():
        return "Name is required"
    if name in {".", ".."}:
        return "Job name cannot be . or .."
    if name != name.strip():
        return "Job name cannot start or end with whitespace"
    if "/" in name or "\\" in name:
        return "Job name cannot contain path separators"
    if any(ord(char) < 32 or 127 <= ord(char) <= 159 for char in name):
        return "Job name cannot contain control characters"
    try:
        length = len(name.encode("utf-8"))
    except UnicodeEncodeError:
        return "Job name contains invalid Unicode characters"
    if length > 120:
        return "Job name must not exceed 120 UTF-8 bytes"
    return None


def validate_job_name(name: str) -> str:
    error = job_name_error(name)
    if error:
        raise ValueError(error)
    return name


class EntityType(str, Enum):
    PROTEIN = "protein"
    DNA = "dna"
    RNA = "rna"
    LIGAND = "ligand"
    CCD_CODE = "ccd_code"
    ION = "ion"


# Per-type copies ceiling (Server front-end: sequence/CCD 1000, ligand/ion 50).
COPIES_LIMITS = {
    EntityType.PROTEIN: 1000,
    EntityType.DNA: 1000,
    EntityType.RNA: 1000,
    EntityType.CCD_CODE: 1000,
    EntityType.LIGAND: 50,
    EntityType.ION: 50,
}

PROTEIN_ALLOWED = set(string.ascii_uppercase) - set("BJOUXZ")
DNA_ALLOWED = set("ACGT")
RNA_ALLOWED = set("ACGU")
MIN_POLYMER_LENGTH = 4


def copies_limit(entity_type: EntityType) -> int:
    return COPIES_LIMITS.get(entity_type, 1000)


def copies_error(copies: int, entity_type: EntityType) -> Optional[str]:
    """Server-style copies message, or None when the value is in range."""
    if copies < 1:
        return "Below 1"
    limit = copies_limit(entity_type)
    if copies > limit:
        return f"Exceeds {limit}"
    return None


def sequence_error(entity_type: EntityType, sequence: str) -> Optional[str]:
    """Server-style sequence message, or None when the sequence is usable."""
    if entity_type == EntityType.PROTEIN:
        if set(sequence) - PROTEIN_ALLOWED:
            return (
                "Use standard amino acid letters (exclude B, J, O, U, X, and Z)."
            )
    elif entity_type == EntityType.DNA:
        if set(sequence) - DNA_ALLOWED:
            return "DNA sequences use A, C, G, and T."
    elif entity_type == EntityType.RNA:
        if set(sequence) - RNA_ALLOWED:
            return "RNA sequences use A, C, G, and U."
    else:
        return None
    if 0 < len(sequence) < MIN_POLYMER_LENGTH:
        return f"Enter at least {MIN_POLYMER_LENGTH} amino acids"
    return None


class ProteinModification(BaseModel):
    """A protein post-translational modification in AF3 input format."""

    ptm_type: str
    ptm_position: int = Field(ge=1)


class NucleicAcidModification(BaseModel):
    """A DNA or RNA base modification in AF3 input format."""

    modification_type: str
    base_position: int = Field(ge=1)


class TemplateSpec(BaseModel):
    """A custom structural template and its residue mapping."""

    mmcif: Optional[str] = None
    mmcif_path: Optional[str] = None
    query_indices: List[int]
    template_indices: List[int]

    @field_validator("query_indices", "template_indices")
    @classmethod
    def _nonnegative_indices(cls, values: List[int]) -> List[int]:
        if any(index < 0 for index in values):
            raise ValueError("Template indices must be non-negative")
        return values

    @model_validator(mode="after")
    def _validate_template(self) -> "TemplateSpec":
        if bool(self.mmcif) == bool(self.mmcif_path):
            raise ValueError("Specify exactly one of mmcif or mmcif_path")
        if not self.query_indices or len(self.query_indices) != len(self.template_indices):
            raise ValueError("Query and template index lists must have equal non-zero lengths")
        if len(set(self.query_indices)) != len(self.query_indices):
            raise ValueError("Template query indices must be unique")
        return self


class EntitySpec(BaseModel):
    """One molecular entity as edited in the TUI."""

    entity_type: EntityType
    sequence: str = ""
    copies: int = Field(default=1, ge=1)
    ids: List[str] = Field(default_factory=list)
    description: Optional[str] = None
    ccd_codes: List[str] = Field(default_factory=list)
    # Ligand: CCD code (without CCD_ prefix) or SMILES
    ccd_code: str = ""
    smiles: str = ""
    # Explicit MSA values, including empty strings, disable database search.
    unpaired_msa: Optional[str] = None
    paired_msa: Optional[str] = None
    unpaired_msa_path: Optional[str] = None
    paired_msa_path: Optional[str] = None
    modifications: List[Union[ProteinModification, NucleicAcidModification]] = Field(default_factory=list)
    # None uses automatic template search; [] explicitly disables templates.
    templates: Optional[List[TemplateSpec]] = None
    prepared_search_query: Optional[tuple[EntityType, str]] = None

    @field_validator("ids")
    @classmethod
    def _validate_ids(cls, values):
        if any(not re.fullmatch(r"[A-Z]+", item) for item in values) or len(set(values)) != len(values):
            raise ValueError("Chain IDs must be unique uppercase letters")
        return values

    @field_validator("ccd_codes")
    @classmethod
    def _normalize_codes(cls, values):
        codes = [value.strip().removeprefix("CCD_") for value in values]
        if any(not value or re.search(r"\s", value) for value in codes):
            raise ValueError("CCD component IDs must be non-empty without spaces")
        return codes

    @property
    def component_codes(self) -> List[str]:
        return list(self.ccd_codes) if self.ccd_codes else ([self.ccd_code] if self.ccd_code else [])

    @property
    def has_unpaired_msa(self) -> bool:
        return self.unpaired_msa is not None or bool(self.unpaired_msa_path)

    @property
    def has_paired_msa(self) -> bool:
        return self.paired_msa is not None or bool(self.paired_msa_path)

    @field_validator("sequence")
    @classmethod
    def _strip_seq(cls, v: str) -> str:
        return re.sub(r"\s+", "", v or "").upper()

    @field_validator("ccd_code")
    @classmethod
    def _norm_ccd(cls, v: str) -> str:
        v = (v or "").strip().upper()
        if v.startswith("CCD_"):
            v = v[4:]
        return v

    @field_validator("modifications")
    @classmethod
    def _validate_modification_positions(
        cls, values: List[Union[ProteinModification, NucleicAcidModification]], info
    ):
        sequence = info.data.get("sequence", "")
        entity_type = info.data.get("entity_type")
        for item in values:
            if isinstance(item, ProteinModification):
                if entity_type != EntityType.PROTEIN:
                    raise ValueError("PTMs are only supported on protein entities")
                position = item.ptm_position
            else:
                if entity_type not in (EntityType.DNA, EntityType.RNA):
                    raise ValueError("Base modifications are only supported on DNA or RNA")
                position = item.base_position
            if position > len(sequence):
                raise ValueError("Modification positions must be within the sequence")
        return values

    @field_validator("templates")
    @classmethod
    def _validate_query_indices(
        cls, values: Optional[List[TemplateSpec]], info
    ) -> Optional[List[TemplateSpec]]:
        sequence = info.data.get("sequence", "")
        if values is not None and any(
            index >= len(sequence)
            for template in values
            for index in template.query_indices
        ):
            raise ValueError("Template query indices must be within the protein sequence")
        return values

    def label(self) -> str:
        if self.entity_type == EntityType.CCD_CODE:
            return f"ccd:{self.ccd_code or '?'} x{self.copies}"
        if self.entity_type == EntityType.LIGAND:
            tip = self.ccd_code or (self.smiles[:24] + "…" if len(self.smiles) > 24 else self.smiles)
            return f"ligand:{tip} x{self.copies}"
        if self.entity_type == EntityType.ION:
            return f"ion:{self.ccd_code or '?'} x{self.copies}"
        seq = self.sequence
        preview = seq if len(seq) <= 20 else seq[:17] + "…"
        return f"{self.entity_type.value}:{preview} ({len(seq)}aa) x{self.copies}"

    def token_estimate(self) -> int:
        """Rough token count (protein/DNA/RNA = length; ligand/ion ≈ 1 per copy)."""
        if self.entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA):
            return len(self.sequence) * self.copies
        # Ligand atom count unknown without CCD; count 1 token/copy as floor.
        return max(1, self.copies)


class DsubResources(BaseModel):
    name: str = "af3"
    queue: str = "q_app_cache"
    nprocs: int = 576
    nnodes: int = 1
    stdout: str = "af3_out_%J.log"
    stderr: str = "af3_err_%J.log"


class JobSpec(BaseModel):
    """Full job description before materializing files."""

    name: str = "af3-job"
    entities: List[EntitySpec] = Field(default_factory=list)
    model_seeds: List[int] = Field(default_factory=list)
    bonded_atom_pairs: List[tuple[tuple[str, StrictInt, str], tuple[str, StrictInt, str]]] = Field(default_factory=list)
    user_ccd: Optional[str] = None
    user_ccd_path: Optional[str] = None
    jobs_root: Optional[str] = None
    output_dir: Optional[str] = None
    run_inference: bool = True
    # Execution script variant, independent of the input JSON schema version.
    af3_version: Literal["hw", "bh"] = "hw"
    use_sharded_search: bool = True

    @property
    def can_use_sharded_search(self) -> bool:
        return any(
            bool(entity.sequence)
            and entity.entity_type in (EntityType.PROTEIN, EntityType.RNA)
            and not entity.has_unpaired_msa
            and (entity.entity_type == EntityType.RNA or not entity.has_paired_msa)
            for entity in self.entities
        )

    # Extra flag overrides keyed by flag name (see run_alphafold_flags.yaml)
    flag_overrides: Dict[str, Any] = Field(default_factory=dict)
    dsub: DsubResources = Field(default_factory=DsubResources)
    model_dir: Optional[str] = None
    dialect: str = "alphafold3"
    # Input JSON schema version; encoding may raise it for newer input fields.
    version: int = 1

    @field_validator("name")
    @classmethod
    def _validate_name(cls, v: str) -> str:
        return validate_job_name(v or "af3-job")

    @property
    def uses_bh_launcher(self) -> bool:
        return self.af3_version == "bh" and self.run_inference

    @property
    def inferred_run_data_pipeline(self) -> bool:
        return any(
            bool(entity.sequence)
            and (
                (
                    entity.entity_type in (EntityType.PROTEIN, EntityType.RNA)
                    and not entity.has_unpaired_msa
                )
                or (
                    entity.entity_type == EntityType.PROTEIN
                    and (
                        entity.templates is None
                        or not entity.has_paired_msa
                    )
                )
            )
            for entity in self.entities
        )

    def discard_stale_search_results(self) -> None:
        for index, entity in enumerate(self.entities):
            if entity.prepared_search_query is None:
                continue
            if entity.prepared_search_query == (entity.entity_type, entity.sequence):
                continue
            self.entities[index] = entity.model_copy(update={
                "unpaired_msa": None,
                "paired_msa": None,
                "unpaired_msa_path": None,
                "paired_msa_path": None,
                "templates": None,
                "prepared_search_query": None,
            })

    def ensure_seed(self) -> None:
        if not self.model_seeds:
            import random

            self.model_seeds = [random.randint(1, 2**31 - 1)]

    def total_tokens(self) -> int:
        return sum(e.token_estimate() for e in self.entities)

    def has_custom_msa(self) -> bool:
        return any(
            bool(e.unpaired_msa) or bool(e.paired_msa)
            for e in self.entities
        )


def chain_ids(n: int) -> List[str]:
    """Reverse-spreadsheet style IDs: A..Z, AA, BA, ..."""
    if n <= 0:
        return []
    out = []
    for number in range(n):
        value = number + 1
        text = ""
        while value:
            value, remainder = divmod(value - 1, 26)
            text += string.ascii_uppercase[remainder]
        out.append(text)
    return out


EntityUnion = Union[EntitySpec]
