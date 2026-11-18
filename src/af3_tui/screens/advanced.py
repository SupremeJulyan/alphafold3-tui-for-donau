"""Advanced settings: pipeline, model path, flags, and dsub."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import (
    Button,
    Checkbox,
    Footer,
    Header,
    Input,
    Label,
    Static,
    Select,
    TextArea,
)

from af3_tui.backend.config import load_defaults, save_user_settings
from af3_tui.i18n import current_language, tr
from af3_tui.backend.flags import FlagDef, FlagRegistry
from af3_tui.backend.models import JobSpec
from af3_tui.path_input import PathAutocompleteInput


def _is_path_flag(flag: FlagDef) -> bool:
    name = flag.name.lower()
    return name.endswith(("_path", "_dir", "_file")) or "_path_" in name


class AdvancedScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_screen", tr("Back")),
        Binding("s", "save", tr("Save")),
    ]

    CSS = """
    .section { margin-top: 1; text-style: bold; }
    .row { height: auto; margin-bottom: 1; }
    #dsub_fields { height: auto; width: 1fr; }
    .setting-field { height: auto; margin-bottom: 1; }
    #flag_help { color: $text-muted; }
    #language { width: 1fr; }
    .path-list { height: auto; }
    .path-row { height: 3; margin-bottom: 1; }
    .path-row Input { width: 1fr; height: 3; }
    .path-row Button { width: 14; height: 3; }
    #adv_body { padding: 1 3; }
    .section { border-left: solid $primary; padding-left: 1; }
    """

    def __init__(self, job: JobSpec) -> None:
        super().__init__()
        self.job = job
        self.registry = FlagRegistry.from_config()
        self._path_row_next: Dict[str, int] = {}
        pdb_flag = self.registry.defs.get("pdb_database_path")
        if pdb_flag is None:
            self.registry.defs["pdb_database_path"] = FlagDef(
                name="pdb_database_path",
                type="str",
                group="pipeline",
                ui_visible=True,
                help="PDB database directory containing template mmCIF files",
            )
        else:
            pdb_flag.group = "pipeline"
            pdb_flag.ui_visible = True

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(id="adv_body"):
            yield Static(tr("Job configuration"))
            yield Static(tr("Language"), classes="section")
            yield Select(
                [(tr("English"), "en"), (tr("简体中文"), "zh")],
                value=load_defaults().get("language", "en"),
                allow_blank=False,
                id="language",
            )
            yield Static(tr("Model directory"), classes="section")
            yield PathAutocompleteInput(value=self.job.model_dir or "", id="model_dir")

            yield Static(tr("Donau allocation"), classes="section")
            with Vertical(id="dsub_fields"):
                with Vertical(classes="setting-field"):
                    yield Label(tr("Name"))
                    yield Input(value=self.job.dsub.name, id="dsub_name")
                with Vertical(classes="setting-field"):
                    yield Label(tr("N (cores <= 576)"))
                    yield Input(value=str(self.job.dsub.nprocs), id="dsub_nprocs")
                with Vertical(classes="setting-field"):
                    yield Label(tr("Queue"))
                    yield Input(value=self.job.dsub.queue, id="dsub_queue")

            yield Static(tr("run_alphafold arguments"), classes="section")
            yield Static(
                tr("Flag definitions are read from config/run_alphafold_flags.yaml."),
                id="flag_help",
            )
            hidden_flags = {
                "model_dir",
                "run_data_pipeline",
                "run_inference",
                "json_path",
                "output_dir",
                "cpu_device",
                "gpu_device",
                "use_cpu",
                "flash_attention_implementation",
            }
            grouped_flags: Dict[str, list[FlagDef]] = {}
            for fd in self.registry.visible_flags():
                if fd.name not in hidden_flags:
                    grouped_flags.setdefault(fd.group or "other", []).append(fd)
            group_titles = {
                "core": "Core",
                "pipeline": "Pipeline",
                "device": "Device",
                "tuning": "Tuning",
                "output": "Output",
            }
            group_order = ["core", "pipeline", "device", "tuning", "output"]
            group_order.extend(sorted(set(grouped_flags) - set(group_order)))
            for group in group_order:
                flags = grouped_flags.get(group, [])
                if not flags:
                    continue
                yield Static(f"{tr(group_titles.get(group, group.title()))} flags", classes="section")
                for fd in flags:
                    cur = self.job.flag_overrides.get(fd.name, fd.default)
                    wid = f"flag__{fd.name}"
                    yield Label(f"--{fd.name}  ({fd.type})  {tr(fd.help)}")
                    if fd.type == "bool":
                        yield Checkbox(
                            fd.name,
                            value=bool(cur) if cur is not None else False,
                            id=wid,
                        )
                    else:
                        if isinstance(cur, list):
                            separator = "\n" if fd.name == "db_dir" else ","
                            val = separator.join(str(x) for x in cur)
                        else:
                            val = "" if cur is None else str(cur)
                        if fd.type == "list" and _is_path_flag(fd):
                            paths = cur if isinstance(cur, list) else [item.strip() for item in val.splitlines() if item.strip()]
                            if not paths:
                                paths = [""]
                            self._path_row_next[fd.name] = len(paths)
                            with Vertical(id=f"{wid}__paths", classes="path-list"):
                                yield Button(tr("Add path"), id=f"add_path__{fd.name}", disabled=len(paths) >= 10)
                                for index, path_value in enumerate(paths):
                                    with Horizontal(id=f"path_row__{fd.name}__{index}", classes="path-row"):
                                        yield PathAutocompleteInput(value=str(path_value), id=f"{wid}__{index}")
                                        yield Button(tr("Remove path"), id=f"remove_path__{fd.name}__{index}")
                        elif fd.type == "list":
                            yield TextArea(text=val, id=wid)
                        elif _is_path_flag(fd):
                            yield PathAutocompleteInput(
                                value=val,
                                id=wid,
                                placeholder=tr("leave empty to omit"),
                            )
                        else:
                            yield Input(
                                value=val,
                                id=wid,
                                placeholder=tr("leave empty to omit"),
                            )

            with Horizontal(classes="row"):
                yield Button(tr("Save changes"), id="btn_save")
                yield Button(tr("Discard"), id="btn_cancel")
        yield Footer()

    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if button_id == "btn_save":
            self.action_save()
        elif button_id == "btn_cancel":
            self.app.pop_screen()
        elif button_id.startswith("add_path__"):
            await self._add_path_row(button_id.removeprefix("add_path__"))
        elif button_id.startswith("remove_path__"):
            path_key = button_id.removeprefix("remove_path__")
            flag_name, row_index = path_key.rsplit("__", 1)
            container = self.query_one(f"#flag__{flag_name}__paths", Vertical)
            await self.query_one(f"#path_row__{flag_name}__{row_index}", Horizontal).remove()
            self.query_one(f"#add_path__{flag_name}", Button).disabled = False

    async def _add_path_row(self, flag_name: str, value: str = "") -> None:
        container = self.query_one(f"#flag__{flag_name}__paths", Vertical)
        if len(list(container.query(".path-row"))) >= 10:
            self.notify(tr("A maximum of 10 paths is allowed."), severity="warning")
            return
        row_index = self._path_row_next.get(flag_name, 0)
        self._path_row_next[flag_name] = row_index + 1
        row = Horizontal(id=f"path_row__{flag_name}__{row_index}", classes="path-row")
        await container.mount(row)
        await row.mount(
            PathAutocompleteInput(value=value, id=f"flag__{flag_name}__{row_index}"),
            Button(tr("Remove path"), id=f"remove_path__{flag_name}__{row_index}"),
        )
        if len(list(container.query(".path-row"))) >= 10:
            self.query_one(f"#add_path__{flag_name}", Button).disabled = True

    def action_save(self) -> None:
        self._apply()
        selected_language = str(self.query_one("#language", Select).value or "en")
        language_changed = selected_language != current_language()
        screens = getattr(self.app, "screen_stack", [])
        underlying_screen = screens[-2] if len(screens) > 1 else None
        try:
            save_user_settings(
                {
                    "language": selected_language,
                    "model_dir": self.job.model_dir,
                    "dsub": {
                        "name": self.job.dsub.name,
                        "queue": self.job.dsub.queue,
                        "nprocs": self.job.dsub.nprocs,
                        "nnodes": self.job.dsub.nnodes,
                    },
                    "flag_overrides": self.job.flag_overrides,
                }
            )
        except (OSError, ValueError, TypeError) as exc:
            self.notify(tr("Could not save advanced settings: {error}", error=exc), severity="error")
            return
        self.notify(tr("Settings saved."))
        self.app.pop_screen()
        if language_changed and underlying_screen is not None:
            refresh = getattr(underlying_screen, "refresh_language", None)
            if callable(refresh):
                refresh()

    def _apply(self) -> None:
        # Pipeline execution is inferred from entity/MSA/template settings.
        self.job.run_data_pipeline = None
        self.job.run_inference = True
        self.job.jobs_root = None
        md = self.query_one("#model_dir", Input).value.strip()
        self.job.model_dir = md or None

        self.job.dsub.name = self.query_one("#dsub_name", Input).value.strip() or "af3"
        self.job.dsub.queue = self.query_one("#dsub_queue", Input).value.strip() or "q_app_cache"
        self.job.dsub.nprocs = int(self.query_one("#dsub_nprocs", Input).value or "576")

        overrides: Dict[str, Any] = dict(self.job.flag_overrides)
        for fd in self.registry.visible_flags():
            if fd.name in {
                "model_dir",
                "run_data_pipeline",
                "run_inference",
                "json_path",
                "output_dir",
            }:
                continue
            wid = f"flag__{fd.name}"
            if fd.type == "list" and _is_path_flag(fd):
                paths = self.query_one(f"#{wid}__paths", Vertical).query(PathAutocompleteInput)
                overrides[fd.name] = [path_input.value.strip() for path_input in paths if path_input.value.strip()]
                continue
            try:
                widget = self.query_one(f"#{wid}")
            except Exception:
                continue
            if fd.type == "bool":
                overrides[fd.name] = widget.value  # type: ignore[attr-defined]
            else:
                raw = (widget.text if isinstance(widget, TextArea) else widget.value).strip()
                if raw == "":
                    overrides.pop(fd.name, None)
                elif fd.type == "int":
                    overrides[fd.name] = int(raw)
                elif fd.type == "float":
                    overrides[fd.name] = float(raw)
                elif fd.type == "list":
                    overrides[fd.name] = [item.strip() for item in raw.split(",") if item.strip()]
                else:
                    overrides[fd.name] = raw
        overrides.pop("run_inference", None)
        overrides.pop("run_data_pipeline", None)
        overrides.pop("cpu_device", None)
        overrides.pop("gpu_device", None)
        overrides.pop("use_cpu", None)
        overrides.pop("flash_attention_implementation", None)
        overrides.pop("template_mmcif_dir", None)
        self.job.flag_overrides = overrides
