"""Advanced settings: pipeline, flags, dsub, and job storage."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, VerticalScroll
from textual.screen import Screen
from textual.widgets import (
    Button,
    Checkbox,
    Footer,
    Header,
    Input,
    Label,
    Static,
)

from af3_tui.backend.config import load_defaults, save_jobs_root
from af3_tui.backend.flags import FlagRegistry
from af3_tui.backend.json_builder import import_any_json
from af3_tui.backend.models import JobSpec
from af3_tui.paths import default_jobs_root
from af3_tui.path_input import PathAutocompleteInput


class AdvancedCheckbox(Checkbox):
    BINDINGS = [
        Binding("space", "toggle_button", show=False),
        Binding("enter", "toggle_button", show=False),
    ]


class AdvancedScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("s", "save", "Save"),
    ]

    CSS = """
    #adv_body { padding: 1 2; }
    .section { margin-top: 1; text-style: bold; }
    .row { height: auto; margin-bottom: 1; }
    #flag_help { color: $text-muted; }
    """

    def __init__(self, job: JobSpec) -> None:
        super().__init__()
        self.job = job
        self.registry = FlagRegistry.from_config()
        self._initial_pipeline_selection = job.effective_run_data_pipeline
        self._initial_pipeline_inference = job.inferred_run_data_pipeline

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(id="adv_body"):
            yield Static("Advanced settings")
            yield Static("Pipeline", classes="section")
            yield AdvancedCheckbox(
                "Run data pipeline (MSA/templates)",
                value=self.job.effective_run_data_pipeline,
                id="run_pipeline",
            )
            yield AdvancedCheckbox(
                "Run inference",
                value=self.job.run_inference,
                id="run_inference",
            )

            defaults = load_defaults()
            jobs_root = self.job.jobs_root or defaults.get("jobs_root") or default_jobs_root()
            yield Static("Job storage", classes="section")
            yield Label("Jobs directory")
            yield PathAutocompleteInput(value=str(jobs_root), id="jobs_root")

            yield Label("Model dir")
            yield PathAutocompleteInput(value=self.job.model_dir or "", id="model_dir")

            yield Static("DSUB resources", classes="section")
            with Horizontal(classes="row"):
                yield Label("Name")
                yield Input(value=self.job.dsub.name, id="dsub_name")
                yield Label("Queue")
                yield Input(value=self.job.dsub.queue, id="dsub_queue")
            with Horizontal(classes="row"):
                yield Label("N (procs)")
                yield Input(value=str(self.job.dsub.nprocs), id="dsub_nprocs")
                yield Label("nn (nodes)")
                yield Input(value=str(self.job.dsub.nnodes), id="dsub_nnodes")

            yield Static("run_alphafold flags (from YAML registry)", classes="section")
            yield Static(
                "Add new flags in config/run_alphafold_flags.yaml — no code change.",
                id="flag_help",
            )
            for fd in self.registry.visible_flags():
                if fd.name in {
                    "model_dir",
                    "run_data_pipeline",
                    "run_inference",
                    "json_path",
                    "output_dir",
                }:
                    continue
                cur = self.job.flag_overrides.get(fd.name, fd.default)
                wid = f"flag__{fd.name}"
                yield Label(f"--{fd.name}  ({fd.type})  {fd.help}")
                if fd.type == "bool":
                    yield Checkbox(
                        fd.name,
                        value=bool(cur) if cur is not None else False,
                        id=wid,
                    )
                else:
                    val = "" if cur is None else (
                        ",".join(str(x) for x in cur) if isinstance(cur, list) else str(cur)
                    )
                    yield Input(value=val, id=wid, placeholder="leave empty to omit")

            yield Static("Import JSON", classes="section")
            yield Button("Upload JSON", id="btn_import")
            with VerticalScroll(id="import_form"):
                yield Label("Path to alphafold3 or AlphaFold Server JSON")
                yield PathAutocompleteInput(id="import_path", placeholder="/path/to/job.json")
                with Horizontal(classes="row"):
                    yield Button("Confirm", id="btn_import_confirm", variant="primary")
                    yield Button("Cancel", id="btn_import_cancel")

            with Horizontal(classes="row"):
                yield Button("Save & back", id="btn_save", variant="success")
                yield Button("Cancel", id="btn_cancel")
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#import_form").display = False

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_save":
            self.action_save()
        elif event.button.id == "btn_cancel":
            self.app.pop_screen()
        elif event.button.id == "btn_import":
            self.query_one("#import_form").display = True
            self.query_one("#import_path", Input).focus()
        elif event.button.id == "btn_import_cancel":
            self.query_one("#import_path", Input).value = ""
            self.query_one("#import_form").display = False
            self.query_one("#btn_import", Button).focus()
        elif event.button.id == "btn_import_confirm":
            self._import_json()

    def action_save(self) -> None:
        self._apply()
        try:
            save_jobs_root(self.job.jobs_root)
        except OSError as exc:
            self.notify(f"Could not save jobs directory: {exc}", severity="error")
            return
        self.notify("Advanced settings saved")
        self.app.pop_screen()

    def _apply(self) -> None:
        self.job.run_inference = self.query_one("#run_inference", Checkbox).value

        raw_jobs_root = self.query_one("#jobs_root", Input).value.strip()
        if raw_jobs_root:
            jobs_root = Path(raw_jobs_root).expanduser()
            if not jobs_root.is_absolute():
                jobs_root = Path.home() / jobs_root
            self.job.jobs_root = str(jobs_root)
        else:
            self.job.jobs_root = None

        md = self.query_one("#model_dir", Input).value.strip()
        self.job.model_dir = md or None


        selected_pipeline = self.query_one("#run_pipeline", Checkbox).value
        if selected_pipeline != self._initial_pipeline_selection:
            self.job.run_data_pipeline = (
                None
                if selected_pipeline == self._initial_pipeline_inference
                else selected_pipeline
            )

        self.job.dsub.name = self.query_one("#dsub_name", Input).value.strip() or "af3"
        self.job.dsub.queue = self.query_one("#dsub_queue", Input).value.strip() or "q_app_cache"
        self.job.dsub.nprocs = int(self.query_one("#dsub_nprocs", Input).value or "576")
        self.job.dsub.nnodes = int(self.query_one("#dsub_nnodes", Input).value or "1")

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
            try:
                widget = self.query_one(f"#{wid}")
            except Exception:
                continue
            if fd.type == "bool":
                overrides[fd.name] = widget.value  # type: ignore[attr-defined]
            else:
                raw = widget.value.strip()  # type: ignore[attr-defined]
                if raw == "":
                    overrides.pop(fd.name, None)
                elif fd.type == "int":
                    overrides[fd.name] = int(raw)
                elif fd.type == "float":
                    overrides[fd.name] = float(raw)
                elif fd.type == "list":
                    overrides[fd.name] = [x.strip() for x in raw.split(",") if x.strip()]
                else:
                    overrides[fd.name] = raw
        self.job.flag_overrides = overrides

    def _import_json(self) -> None:
        path_s = self.query_one("#import_path", Input).value.strip()
        if not path_s:
            self.notify("Provide a JSON path", severity="warning")
            return
        path = Path(path_s)
        try:
            imported = import_any_json(path)
        except Exception as exc:
            self.notify(f"Import failed: {exc}", severity="error")
            return
        # Merge into current job
        self.job.name = imported.name
        self.job.entities = imported.entities
        self.job.model_seeds = imported.model_seeds
        self.job.run_data_pipeline = imported.run_data_pipeline
        self.notify(f"Imported {len(imported.entities)} entities from {path.name}")
        self.app.pop_screen()
