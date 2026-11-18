"""Whitelisted PTM and nucleic-acid modifications shown in the editors."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Dict, List, Optional

from af3_tui.backend.ccd import ccd_name
from af3_tui.backend.config import load_yaml
from af3_tui.paths import config_dir

GLYCAN_SENTINEL = "GLYCAN"


@dataclass(frozen=True)
class ModificationChoice:
    code: str
    name: str
    is_glycan: bool = False


def _choices(raw: Any) -> List[ModificationChoice]:
    choices: List[ModificationChoice] = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        code = str(item.get("code") or "").upper()
        name = str(item.get("name") or code)
        if code:
            choices.append(ModificationChoice(code=code, name=name, is_glycan=code == GLYCAN_SENTINEL))
    return choices


@lru_cache(maxsize=1)
def _table() -> Dict[str, Any]:
    return load_yaml(config_dir() / "modifications.yaml")


def protein_choices(residue: str) -> List[ModificationChoice]:
    table = (_table().get("protein_ptms") or {}).get((residue or "").upper()) or []
    return _choices(table)


def glycan_roots() -> List[ModificationChoice]:
    return _choices(_table().get("glycan_roots"))


def dna_choices(base: str) -> List[ModificationChoice]:
    table = (_table().get("dna_modifications") or {}).get((base or "").upper()) or []
    return _choices(table)


def rna_choices(base: str) -> List[ModificationChoice]:
    table = (_table().get("rna_modifications") or {}).get((base or "").upper()) or []
    return _choices(table)


def glycan_root_name(code: str) -> Optional[str]:
    for root in glycan_roots():
        if root.code == (code or "").upper():
            return root.name
    return None


@lru_cache(maxsize=1)
def _name_by_code() -> Dict[str, str]:
    names: Dict[str, str] = {}
    for section in ("protein_ptms", "dna_modifications", "rna_modifications"):
        for entries in (_table().get(section) or {}).values():
            for choice in _choices(entries):
                if not choice.is_glycan:
                    names.setdefault(choice.code, choice.name)
    for root in glycan_roots():
        names[root.code] = f"Glycan chain ({root.code})"
    return names


def modification_name(code: str) -> str:
    """Human-readable name for a stored modification code."""
    upper = (code or "").strip().upper()
    return _name_by_code().get(upper) or ccd_name(upper) or upper


def protein_modification_label(ptm_type: str, ptm_position: int, sequence: str) -> str:
    residue = sequence[ptm_position - 1] if 0 < ptm_position <= len(sequence) else "?"
    return f"{ptm_position}{residue}: {modification_name(ptm_type)}"


def nucleic_modification_label(modification_type: str, base_position: int, sequence: str) -> str:
    base = sequence[base_position - 1] if 0 < base_position <= len(sequence) else "?"
    return f"{base_position}{base}: {modification_name(modification_type)}"
