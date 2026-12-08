"""Schema-driven run_alphafold CLI flag registry."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence

from af3_tui.backend.config import (
    DATABASE_DIRECTORY_FLAGS, load_flag_defs, split_database_directory_overrides,
    system_database_directories,
)


@dataclass
class FlagDef:
    name: str
    type: str
    default: Any = None
    group: str = "core"
    ui_visible: bool = False
    required: bool = False
    enum_values: Optional[List[str]] = None
    help: str = ""
    deprecated: bool = False


@dataclass
class FlagRegistry:
    defs: Dict[str, FlagDef] = field(default_factory=dict)

    @classmethod
    def from_config(cls) -> "FlagRegistry":
        raw = load_flag_defs()
        defs: Dict[str, FlagDef] = {}
        for item in raw.get("flags", []):
            fd = FlagDef(
                name=item["name"],
                type=item.get("type", "str"),
                default=item.get("default"),
                group=item.get("group", "core"),
                ui_visible=bool(item.get("ui_visible", False)),
                required=bool(item.get("required", False)),
                enum_values=item.get("enum_values"),
                help=item.get("help", ""),
                deprecated=bool(item.get("deprecated", False)),
            )
            defs[fd.name] = fd
        return cls(defs=defs)

    def visible_flags(self) -> List[FlagDef]:
        return [
            d
            for d in self.defs.values()
            if d.ui_visible and not d.deprecated
        ]

    def resolve_defaults(self, overrides: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        values = {name: fd.default for name, fd in self.defs.items()}
        if overrides:
            if any(name in overrides for name in DATABASE_DIRECTORY_FLAGS):
                defaults = system_database_directories()
                overrides = split_database_directory_overrides(overrides, defaults)
                for name in DATABASE_DIRECTORY_FLAGS:
                    if name in overrides and not overrides[name]:
                        overrides[name] = defaults[name]
            values.update(overrides)
        return values

    def resolve(
        self,
        *,
        json_path: str,
        output_dir: str,
        model_dir: str,
        run_data_pipeline: bool,
        run_inference: bool,
        overrides: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Merge registry defaults + job overrides into concrete values."""
        values = self.resolve_defaults(overrides)
        managed = {
            "json_path": json_path, "output_dir": output_dir, "model_dir": model_dir,
            "run_data_pipeline": run_data_pipeline, "run_inference": run_inference,
        }
        values.update({name: value for name, value in managed.items() if name not in (overrides or {})})
        values = {name: value for name, value in values.items() if value is not None}
        if not run_data_pipeline:
            for name in DATABASE_DIRECTORY_FLAGS:
                values.pop(name, None)
        return values

    def to_argv(self, values: Dict[str, Any]) -> List[str]:
        """Render absl-style argv tokens."""
        args: List[str] = []
        # Stable order: registry order, then unknown extras
        ordered_names = list(self.defs.keys())
        extras = [k for k in values if k not in self.defs]
        for name in ordered_names + extras:
            if name not in values:
                continue
            val = values[name]
            if val is None or val == "" or val == []:
                continue
            fd = self.defs.get(name)
            ftype = fd.type if fd else _guess_type(val)
            args.extend(_format_flag(name, val, ftype))
        return args


def _guess_type(val: Any) -> str:
    if isinstance(val, bool):
        return "bool"
    if isinstance(val, int):
        return "int"
    if isinstance(val, float):
        return "float"
    if isinstance(val, (list, tuple)):
        return "list"
    return "str"


def _format_flag(name: str, val: Any, ftype: str) -> List[str]:
    if ftype == "bool":
        # absl: --flag / --noflag
        return [f"--{name}" if val else f"--no{name}"]
    if ftype == "list":
        items: Sequence[Any]
        if isinstance(val, str):
            items = [x.strip() for x in val.split(",") if x.strip()]
        else:
            items = list(val)
        out: List[str] = []
        for item in items:
            out.append(f"--{name}={item}")
        return out
    return [f"--{name}={val}"]
