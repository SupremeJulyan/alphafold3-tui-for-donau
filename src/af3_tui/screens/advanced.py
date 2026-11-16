"""Advanced settings: pipeline, seeds, MSA, flags, dsub."""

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
    TextArea,
)

from af3_tui.backend.flags import FlagRegistry
from af3_tui.backend.json_builder import import_any_json
from af3_tui.backend.models import JobSpec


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

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(id="adv_body"):
            yield Static("Advanced settings")
            yield Static("Pipeline / seeds", classes="section")
            yield Checkbox(
                "Run data pipeline (MSA/templates)",
                value=self.job.run_data_pipeline,
                id="run_pipeline",
            )
            yield Checkbox(
                "Run inference",
                value=self.job.run_inference,
                id="run_inference",
            )
            yield Label("Model seeds (comma-separated ints; empty = random on submit)")
            seeds = ",".join(str(s) for s in self.job.model_seeds)
            yield Input(value=seeds, id="seeds", placeholder="e.g. 1,2")
            yield Label("Model dir")
            yield Input(value=self.job.model_dir or "", id="model_dir")

            yield Static("Custom MSA (entity 0 unpaired; disables pipeline)", classes="section")
            msa0 = ""
            if self.job.entities and self.job.entities[0].unpaired_msa:
                msa0 = self.job.entities[0].unpaired_msa or ""
            yield TextArea(msa0, id="msa_text")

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
            yield Label("Path to alphafold3 or AlphaFold Server JSON")
            yield Input(id="import_path", placeholder="/path/to/job.json")
            with Horizontal(classes="row"):
                yield Button("Import JSON", id="btn_import")
                yield Button("Save & back", id="btn_save", variant="success")
                yield Button("Cancel", id="btn_cancel")
        yield Footer()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_save":
            self.action_save()
        elif event.button.id == "btn_cancel":
            self.app.pop_screen()
        elif event.button.id == "btn_import":
            self._import_json()

    def action_save(self) -> None:
        self._apply()
        self.notify("Advanced settings saved")
        self.app.pop_screen()

    def _apply(self) -> None:
        self.job.run_data_pipeline = self.query_one("#run_pipeline", Checkbox).value
        self.job.run_inference = self.query_one("#run_inference", Checkbox).value
        seeds_raw = self.query_one("#seeds", Input).value.strip()
        if seeds_raw:
            self.job.model_seeds = [int(x.strip()) for x in seeds_raw.split(",") if x.strip()]
        else:
            self.job.model_seeds = []
        md = self.query_one("#model_dir", Input).value.strip()
        self.job.model_dir = md or None

        msa = self.query_one("#msa_text", TextArea).text.strip()
        if msa and self.job.entities:
            self.job.entities[0].unpaired_msa = msa
            self.job.run_data_pipeline = False
            self.query_one("#run_pipeline", Checkbox).value = False
        elif self.job.entities:
            # clear only if user emptied and we had set it from here — keep existing if any
            if not msa:
                self.job.entities[0].unpaired_msa = None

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
        # Re-apply MSA pipeline rule
        if self.job.has_custom_msa():
            self.job.run_data_pipeline = False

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
