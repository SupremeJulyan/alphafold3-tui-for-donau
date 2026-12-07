"""Preview and submit screen."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from functools import partial
from pathlib import Path
import random
from typing import Optional

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Header, Input, Label, Select, Static, Switch
from textual.worker import get_current_worker

from af3_tui.backend.ccd import ccd_display, ccd_name, ion_display
from af3_tui.backend.config import save_user_settings
from af3_tui.backend.dsub import DsubSubmitter, SubmitResult
from af3_tui.backend.models import EntityType, JobSpec
from af3_tui.backend.script import job_template_path
from af3_tui.backend.store import JobStore
from af3_tui.i18n import tr

SEED_MIN = 0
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

    CSS = """
    PreviewScreen, PreviewScreen * { text-style: bold; }
    #preview_body { height: 1fr; padding: 2 4; }
    .form-row { height: auto; margin-bottom: 1; }
    .form-row Label { width: 24; color: $text-muted; }
    .form-row Input, .form-row Select { width: 1fr; }
    .seed-row { align-vertical: middle; }
    .seed-row Label { height: 3; content-align: left middle; }
    #seed_count_label { width: 12; }
    #seed_count { width: 8; margin-right: 2; }
    #seed_value_label { width: 12; }
    #seed_auto { margin-left: 1; }
    #seed_auto_label { width: 6; margin-left: 1; }
    #name_hint, #seed_hint { height: auto; color: $text-muted; }
    #name_hint { padding-left: 28; }
    #seed_hint { padding-left: 12; margin-bottom: 1; }
    #summary_table { height: auto; max-height: 12; margin: 1 0; }
    #quota { height: auto; text-style: bold; }
    #quota { margin-bottom: 1; }
    #result { height: auto; }
    #preview_actions { height: auto; padding: 1 4; border-top: solid $primary; }
    #preview_nav { height: auto; width: 1fr; }
    #preview_nav Button { width: 1fr; }
    #btn_submit { width: 1fr; }
    """

    def __init__(self, job: JobSpec, on_queue_saved: Optional[Callable[[str], None]] = None) -> None:
        super().__init__()
        self.job = job
        self._on_queue_saved = on_queue_saved
        self._submitting = False
        if job.name in ("", "af3_job"):
            job.name = datetime.now().strftime("%Y-%m-%d_%H:%M")

    def compose(self) -> ComposeResult:
        seeds = ",".join(str(seed) for seed in self.job.model_seeds)
        seed_auto = not self.job.model_seeds
        with VerticalScroll(id="preview_body"):
            with Horizontal(classes="form-row"):
                yield Label(tr("Job name"))
                yield Input(value=self.job.name, id="job_name")
            yield Static(
                tr("Generated name; edit if needed."),
                id="name_hint",
            )
            with Horizontal(classes="form-row"):
                yield Label(tr("Queue"))
                yield Input(value=self.job.dsub.queue, id="dsub_queue")
            with Horizontal(classes="form-row"):
                yield Label(tr("AF3 version"))
                yield Select(
                    [("hw", "hw"), ("bh", "bh")],
                    value=self.job.af3_version,
                    allow_blank=False,
                    id="af3_version",
                )
            with Horizontal(classes="form-row seed-row"):
                yield Label(tr("Seed count"), id="seed_count_label")
                yield Input(value=str(len(self.job.model_seeds) or 1), id="seed_count", type="integer")
                yield Label(tr("Seed"), id="seed_value_label")
                yield Input(value=seeds, id="model_seed", placeholder=tr("Automatic"))
                yield Switch(value=seed_auto, id="seed_auto")
                yield Label(tr("Automatic"), id="seed_auto_label")
            yield Static(
                tr(
                    "Seed range: {minimum}–{maximum}.",
                    minimum=SEED_MIN,
                    maximum=SEED_MAX,
                ) + "  " + tr("Separate multiple seeds with commas."),
                id="seed_hint",
            )
            if self.job.can_use_sharded_search:
                with Horizontal(classes="form-row seed-row"):
                    yield Label(tr("Sharded search"))
                    yield Switch(value=self.job.use_sharded_search, id="sharded_search")
            yield Label(tr("Input summary"))
            yield DataTable(id="summary_table")
            yield Static(id="quota")
            yield Static(id="result")
        with Horizontal(id="preview_actions"):
            with Horizontal(id="preview_nav"):
                yield Button(tr("Cancel"), id="btn_back")
            yield Button(tr("Submit to Donau"), id="btn_submit")

    def on_mount(self) -> None:
        table = self.query_one("#summary_table", DataTable)
        table.add_columns(tr("Type"), tr("Copies"), tr("Sequence"))
        for row in self._summary_rows():
            table.add_row(*row)
        self.query_one("#model_seed", Input).disabled = not self.job.model_seeds
        remaining = self._remaining_jobs()
        quota_text = (
            tr("Remaining jobs: Unlimited")
            if remaining is None
            else tr("Remaining jobs: {count}", count=remaining)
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
            type_label = tr(_TYPE_LABELS.get(entity.entity_type, entity.entity_type.value))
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
        self.query_one("#btn_submit", Button).disabled = self._submitting or not valid
        self.query_one("#btn_back", Button).disabled = self._submitting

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
            self.notify(tr("Name is required"), severity="warning")
            return False

        queue = self.query_one("#dsub_queue", Input).value.strip()
        if not queue:
            self.notify(tr("Queue is required"), severity="warning")
            return False

        try:
            seed_count = int(self.query_one("#seed_count", Input).value.strip())
            if not 1 <= seed_count <= SEED_MAX + 1:
                raise ValueError
        except ValueError:
            self.notify(tr("Seed count must be a positive integer."), severity="error")
            return False
        if self._seed_auto():
            seeds = random.sample(range(SEED_MIN, SEED_MAX + 1), seed_count)
        else:
            raw_seeds = self.query_one("#model_seed", Input).value.strip()
            try:
                seeds = [int(value.strip()) for value in raw_seeds.split(",")]
            except ValueError:
                self.notify(
                    tr("Enter comma-separated integer seeds."),
                    severity="error",
                )
                return False
            if not seeds or any(seed < SEED_MIN or seed > SEED_MAX for seed in seeds):
                self.notify(
                    tr("Seed range: {minimum}–{maximum}.", minimum=SEED_MIN, maximum=SEED_MAX),
                    severity="error",
                )
                return False

        if len(seeds) != seed_count:
            self.notify(tr("Seed count must match the number of seeds."), severity="error")
            return False

        self.job.af3_version = self.query_one("#af3_version", Select).value
        self.job.run_inference = True
        if self.job.can_use_sharded_search:
            self.job.use_sharded_search = self.query_one("#sharded_search", Switch).value
        self.job.name = JobSpec(name=name).name
        self.job.model_seeds = seeds
        self.job.dsub.queue = queue
        return True

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_back":
            self.app.pop_screen()
        elif event.button.id == "btn_submit":
            self.action_submit()

    def action_submit(self) -> None:
        if self._submitting or not self._apply_submission_fields():
            return
        self._submitting = True
        self._refresh_submit_state()
        self.query_one("#result", Static).update(tr("Submitting to Donau."))
        # The workflow continues when the preview is popped after preprocessing is submitted.
        self.app.run_worker(partial(self._submit_job, self.job.model_copy(deep=True)), thread=True)

    def _submit_job(self, spec: JobSpec) -> None:
        worker = get_current_worker()
        app = self.app
        history = None

        def preparation_submitted(result: SubmitResult) -> None:
            nonlocal history
            if not worker.is_cancelled:
                history = app.call_from_thread(self._submission_finished, result)

        def finish(result: Optional[SubmitResult], error: str = "") -> None:
            if history is None:
                self._submission_finished(result, error)
                return
            if app.screen is history:
                history.action_refresh()
            if result is None or not result.ok:
                app.notify(error if result is None else result.message, severity="error")

        try:
            job_template_path(spec)
            save_user_settings({"dsub": {"queue": spec.dsub.queue}})
            if self._on_queue_saved is not None and not worker.is_cancelled:
                app.call_from_thread(self._on_queue_saved, spec.dsub.queue)
            result = DsubSubmitter().submit(
                spec, cancelled=lambda: worker.is_cancelled,
                on_preparation_submitted=preparation_submitted,
            )
        except Exception as exc:
            if not worker.is_cancelled:
                app.call_from_thread(finish, None, str(exc))
        else:
            if not worker.is_cancelled:
                app.call_from_thread(finish, result)

    def _submission_finished(
        self, result: Optional[SubmitResult], error: str = ""
    ):
        self._submitting = False
        self._refresh_submit_state()
        if result is None:
            self.query_one("#result", Static).update(f"Failed: {error}")
            self.notify(error, severity="error")
            return
        msg = (
            f"{'Submitted' if result.ok else 'Submit failed'}\n"
            f"job_dir: {result.job_dir}\n"
            f"dsub_job_id: {result.dsub_job_id}\n"
            f"{result.message}"
        )
        self.query_one("#result", Static).update(msg)
        self.notify(msg.split("\n")[0], severity="information" if result.ok else "error")
        if result.ok:
            from af3_tui.screens.history import HistoryScreen

            history = HistoryScreen(self.job)
            self.app.switch_screen(history)
            return history
        return None
