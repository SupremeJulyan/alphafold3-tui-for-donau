"""Offline CCD name lookup for Server-style CCD Code entities."""

from __future__ import annotations

from functools import lru_cache
from typing import Any, Dict, Optional

from af3_tui.backend.config import load_yaml
from af3_tui.paths import config_dir


@lru_cache(maxsize=1)
def _ccd_table() -> Dict[str, Any]:
    data = load_yaml(config_dir() / "ccd_codes.yaml")
    raw_names = data.get("names") or {}
    names = {str(code).upper(): str(name) for code, name in raw_names.items()}
    raw_display = data.get("ligand_names") or {}
    display = {str(code).upper(): str(name) for code, name in raw_display.items()}
    return {
        "version": str(data.get("version") or ""),
        "names": names,
        "ligand_names": display,
    }


def ccd_version() -> str:
    """Dictionary version exposed as UI metadata (`CCD version: ...`)."""
    return str(_ccd_table()["version"])


def ccd_name(code: str) -> Optional[str]:
    """Chemical name for a CCD code, or None when the local subset lacks it."""
    return _ccd_table()["names"].get((code or "").strip().upper())


def ccd_display(code: str) -> str:
    """Render a ligand option as ``CODE – Server name`` like the web picker."""
    upper = (code or "").strip().upper()
    display = _ccd_table()["ligand_names"].get(upper)
    if display:
        return f"{upper} – {display}"
    name = ccd_name(upper)
    return f"{upper} – {name}" if name else str(code or "")


def ccd_known(code: str) -> bool:
    return ccd_name(code) is not None


_ION_LABELS = {
    "MG": "Mg²⁺",
    "ZN": "Zn²⁺",
    "CL": "Cl⁻",
    "CA": "Ca²⁺",
    "NA": "Na⁺",
    "MN": "Mn²⁺",
    "K": "K⁺",
    "FE": "Fe³⁺",
    "CU": "Cu²⁺",
    "CO": "Co²⁺",
}


def ion_display(code: str) -> str:
    """Render ion CCD codes the way the Server does (Mg²⁺, Cl⁻, ...)."""
    return _ION_LABELS.get(str(code or "").upper(), str(code or ""))
