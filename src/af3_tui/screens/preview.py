"""Preview and submit screen."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Optional

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Footer, Header, Input, Label, Static, Switch

from af3_tui.backend.ccd import ccd_display, ccd_name, ion_display
from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.models import EntityType, JobSpec
from af3_tui.backend.store import JobStore

SEED_MIN = 1
SEED_MAX = 2147478647

_TYPE_LABELS = {
    EntityType.PROTEIN: "Protein",
    EntityType.DNA: "DNA",
    EntityType.RNA: "RNA",
    EntityType.LIGAND: "Ligand",
    EntityType.CCD_CODE: "CCD Code",
    EntityType.ION: "Ion",
}


class PreviewScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("s", "submit", "Submit"),
        Binding("d", "dry_run", "Dry-run"),
    ]

    CSS = """
    #preview_body { height: 1fr; padding: 1 2; }
    .form-row { height: auto; margin-bottom: 1; }
    .form-row Label { width: 28; }
    .form-row Input { width: 1fr; }
    #name_hint, #seed_hint { height: auto; color: $text-muted; padding-left: 28; }
    #summary_table { height: auto; max-height: 12; margin: 1 0; }
    #quota { height: auto; text-style: bold; margin-bottom: 1; }
    #result { height: auto; }
    #preview_actions { height: auto; padding: 0 2; }
    #preview_nav { height: 3; }
    #preview_nav Button { width: 1fr; }
    #btn_submit { width: 1fr; }
    """

    def __init__(self, job: JobSpec) -> None:
        super().__init__()
        self.job = job
        if job.name in ("", "af3_job"):
            job.name = datetime.now().strftime("%Y-%m-%d_%H:%M")

    def compose(self) -> ComposeResult:
        seeds = ",".join(str(seed) for seed in self.job.model_seeds)
        seed_auto = not self.job.model_seeds
        with VerticalScroll(id="preview_body"):
            with Horizontal(classes="form-row"):
                yield Label("Job name")
                yield Input(value=self.job.name, id="job_name")
            yield Static(
                "We've generated a job name for you, please edit",
                id="name_hint",
            )
            with Horizontal(classes="form-row"):
                yield Label("Seed")
                yield Input(value=seeds, id="model_seed", placeholder="Auto")
                yield Switch(value=seed_auto, id="seed_auto")
                yield Label("Auto")
            yield Static(
                f"Specify a seed between {SEED_MIN} and {SEED_MAX}",
                id="seed_hint",
            )
            yield Label("Summary")
            yield DataTable(id="summary_table")
            yield Static(id="quota")
            yield Static(id="result")
        with Vertical(id="preview_actions"):
            with Horizontal(id="preview_nav"):
                yield Button("Go back and edit this job", id="btn_back")
            yield Button("Confirm and submit job", id="btn_submit")
        yield Footer()

    def on_mount(self) -> None:
        table = self.query_one("#summary_table", DataTable)
        table.add_columns("Type", "Copies", "Sequence")
        for row in self._summary_rows():
            table.add_row(*row)
        self.query_one("#model_seed", Input).disabled = not self.job.model_seeds
        remaining = self._remaining_jobs()
        quota_text = (
            "Remaining jobs: Unlimited"
            if remaining is None
            else f"Remaining jobs: {remaining}"
        )
        self.query_one("#quota", Static).update(quota_text)
        self._refresh_submit_state()

    def _remaining_jobs(self) -> Optional[int]:
        store = (
            JobStore(root=Path(self.job.jobs_root).expanduser())
            if self.job.jobs_root
            else JobStore()
        )
        return store.remaining_jobs()

    def _summary_rows(self) -> list[tuple[str, str, str]]:
        rows: list[tuple[str, str, str]] = []
        for entity in self.job.entities:
            type_label = _TYPE_LABELS.get(entity.entity_type, entity.entity_type.value)
            if entity.entity_type in (EntityType.DNA, EntityType.RNA):
                details = f"5'-{entity.sequence}-3'"
            elif entity.entity_type == EntityType.PROTEIN:
                details = entity.sequence
            elif entity.entity_type == EntityType.ION:
                details = ion_display(entity.ccd_code or "")
            elif entity.entity_type == EntityType.LIGAND and entity.ccd_code:
                details = ccd_display(entity.ccd_code)
            elif entity.ccd_code:
                name = ccd_name(entity.ccd_code)
                details = f"{entity.ccd_code} – {name}" if name else entity.ccd_code
            else:
                details = entity.smiles
            rows.append((type_label, str(entity.copies), details))
        return rows

    def _seed_auto(self) -> bool:
        return self.query_one("#seed_auto", Switch).value

    def _refresh_submit_state(self) -> None:
        valid = bool(self.query_one("#job_name", Input).value.strip())
        self.query_one("#btn_submit", Button).disabled = not valid

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "job_name":
            self._refresh_submit_state()

    def on_switch_changed(self, event: Switch.Changed) -> None:
        if event.switch.id != "seed_auto":
            return
        seed_input = self.query_one("#model_seed", Input)
        seed_input.disabled = event.value
        if event.value:
            seed_input.value = ""
        elif not seed_input.value.strip():
            seed_input.value = str(SEED_MIN)

    def _apply_submission_fields(self) -> bool:
        name = self.query_one("#job_name", Input).value.strip()
        if not name:
            self.notify("Name is required", severity="warning")
            return False

        if self._seed_auto():
            seeds: list[int] = []
        else:
            raw_seeds = self.query_one("#model_seed", Input).value.strip()
            try:
                seeds = [int(value.strip()) for value in raw_seeds.split(",") if value.strip()]
            except ValueError:
                self.notify(
                    "Model seed must be an integer or comma-separated integers",
                    severity="error",
                )
                return False
            if not seeds or any(seed < SEED_MIN or seed > SEED_MAX for seed in seeds):
                self.notify(
                    f"Seed must be between {SEED_MIN} and {SEED_MAX}",
                    severity="error",
                )
                return False

        self.job.name = JobSpec(name=name).name
        self.job.model_seeds = seeds
        return True

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_back":
            self.app.pop_screen()
        elif event.button.id == "btn_dry":
            self.action_dry_run()
        elif event.button.id == "btn_submit":
            self.action_submit()

    def action_dry_run(self) -> None:
        self._do_submit(dry_run=True)

    def action_submit(self) -> None:
        self._do_submit(dry_run=False)

    def _do_submit(self, dry_run: bool) -> None:
        if not self._apply_submission_fields():
            return
        try:
            result = DsubSubmitter().submit(self.job, dry_run=dry_run)
        except Exception as exc:
            self.query_one("#result", Static).update(f"Failed: {exc}")
            self.notify(str(exc), severity="error")
            return
        msg = (
            f"{'Dry-run OK' if dry_run else ('Submitted' if result.ok else 'Submit failed')}\n"
            f"job_dir: {result.job_dir}\n"
            f"dsub_job_id: {result.dsub_job_id}\n"
            f"{result.message}"
        )
        self.query_one("#result", Static).update(msg)
        self.notify(msg.split("\n")[0], severity="information" if result.ok else "error")
        if result.ok and not dry_run:
            from af3_tui.screens.history import HistoryScreen

            self.app.pop_screen()
            self.app.push_screen(HistoryScreen(self.job))
