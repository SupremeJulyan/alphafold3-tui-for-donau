"""Preview and submit screen."""

from __future__ import annotations

from collections.abc import Callable
from functools import partial
from pathlib import Path
import random
from typing import Optional

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, DataTable, Header, Input, Label, Select, Static, Switch
from textual.worker import get_current_worker

from af3_tui.backend.ccd import ccd_display, ion_display
from af3_tui.backend.config import save_user_settings
from af3_tui.backend.dsub import DsubSubmitter, SubmitResult
from af3_tui.backend.models import EntityType, JobSpec, job_name_error
from af3_tui.backend.json_builder import build_af3_dict
from af3_tui.backend.chemistry import validate_execution_compatibility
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
    #job_name_error { height: auto; color: $error; margin-bottom: 1; }
    #seed_hint { height: auto; color: $text-muted; }
    #seed_hint { padding-left: 12; margin-bottom: 1; }
    #summary_table { height: auto; max-height: 12; margin: 1 0; }
    #input_options_summary { height: auto; margin-bottom: 1; }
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
        self._remembered_queue = job.dsub.queue
        self._submitting = False
        if not job.name:
            job.name = "af3-job"

    def compose(self) -> ComposeResult:
        seeds = ",".join(str(seed) for seed in self.job.model_seeds)
        seed_auto = not self.job.model_seeds
        with VerticalScroll(id="preview_body"):
            with Horizontal(classes="form-row"):
                yield Label(tr("Job name"))
                yield Input(value=self.job.name, id="job_name")
            yield Static(id="job_name_error", markup=False)
            with Horizontal(classes="form-row"):
                yield Label(tr("Queue"))
                yield Input(value=self.job.dsub.queue, id="dsub_queue")
            with Horizontal(classes="form-row"):
                yield Label(tr("AF3 execution script version"))
                yield Select(
                    [("hw", "hw"), ("bh", "bh")],
                    value="bh",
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
            yield Static(id="input_options_summary", markup=False)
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
        self.query_one("#input_options_summary", Static).update(self._input_options_summary())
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
            elif entity.component_codes:
                details = ", ".join(entity.component_codes)
                if len(entity.component_codes) == 1:
                    details = ccd_display(entity.component_codes[0])
            else:
                details = entity.smiles
            details = self._brief(details)
            rows.append((type_label, str(entity.copies), details))
        return rows

    @staticmethod
    def _brief(value: str, limit: int = 100) -> str:
        text = " ".join(value.split())
        return text if len(text) <= limit else text[:limit - 1] + "…"

    def _input_options_summary(self) -> str:
        """Summarize every configured JSON field without dumping large payloads."""
        data = build_af3_dict(self.job)
        lines = [f"dialect: {data['dialect']} · JSON version: {data['version']}"]
        # Name and modelSeeds are editable immediately above this overview.
        for index, (item, entity) in enumerate(zip(data["sequences"], self.job.entities), 1):
            kind, body = next(iter(item.items()))
            ids = body["id"]
            identity = ", ".join(ids) if isinstance(ids, list) else ids
            lines.append(f"{index}. {tr(_TYPE_LABELS[entity.entity_type])} · id: {self._brief(identity)}")
            for key, value in body.items():
                if key in ("id", "sequence", "ccdCodes", "smiles"):
                    # Base inputs also appear in the table; include lengths and definition mode here.
                    if key == "sequence":
                        lines.append(f"   sequence: {tr('{count} residues', count=len(value))}")
                    elif key == "ccdCodes":
                        lines.append(f"   ccdCodes ({len(value)}): {self._brief(', '.join(value))}")
                    elif key == "smiles":
                        lines.append(f"   smiles: {self._brief(value)}")
                    continue
                if key in ("unpairedMsa", "pairedMsa"):
                    summary = tr("Disabled (empty value)") if value == "" else tr(
                        "Inline text: {count} characters", count=len(value))
                elif key == "templates":
                    if not value:
                        lines.append("   templates: " + tr("Disabled (empty list)"))
                        continue
                    lines.append(f"   templates: {len(value)}")
                    for number, template in enumerate(value, 1):
                        source = template.get("mmcifPath") or tr(
                            "Inline text: {count} characters", count=len(template.get("mmcif", "")))
                        mapping = list(zip(template["queryIndices"], template["templateIndices"]))
                        pairs = ", ".join(f"{q}→{t}" for q, t in mapping[:4])
                        if len(mapping) > 4:
                            pairs += ", …"
                        lines.append(f"      {number}. {source}; queryIndices→templateIndices ({len(mapping)}): {pairs}")
                    continue
                elif key == "modifications":
                    items = []
                    for modification in value[:4]:
                        code = modification.get("ptmType", modification.get("modificationType"))
                        position = modification.get("ptmPosition", modification.get("basePosition"))
                        items.append(f"{position}:{code}")
                    summary = f"{len(value)} · " + self._brief(", ".join(items))
                    if len(value) > 4:
                        summary += ", …"
                elif key.endswith("Path"):
                    summary = value
                else:
                    summary = self._brief(str(value)) if value else tr("Empty value")
                lines.append(f"   {key}: {summary}")
        if data.get("bondedAtomPairs"):
            bonds = data["bondedAtomPairs"]
            lines.append(f"bondedAtomPairs: {len(bonds)}")
            for left, right in bonds[:4]:
                lines.append("   " + ":".join(map(str, left)) + " ↔ " + ":".join(map(str, right)))
            if len(bonds) > 4:
                lines.append("   …")
        if self.job.user_ccd_path:
            lines.append("userCCDPath: " + self.job.user_ccd_path)
        if data.get("userCCD"):
            lines.append("userCCD: " + tr("Inline text: {count} characters", count=len(data["userCCD"])))
        return "\n".join(lines)

    def _seed_auto(self) -> bool:
        return self.query_one("#seed_auto", Switch).value

    def _refresh_submit_state(self) -> None:
        error = job_name_error(self.query_one("#job_name", Input).value)
        message = self.query_one("#job_name_error", Static)
        message.update(tr(error) if error else "")
        message.display = bool(error)
        valid = error is None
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
        name = self.query_one("#job_name", Input).value
        error = job_name_error(name)
        if error:
            self.notify(tr(error), severity="warning")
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
        try:
            validate_execution_compatibility(self.job)
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return False
        return True

    def _remember_queue(self, queue: str) -> bool:
        try:
            save_user_settings({"dsub": {"queue": queue}})
        except (OSError, ValueError) as exc:
            self.notify(tr("Could not save queue: {error}", error=exc), severity="error")
            return False
        self._remembered_queue = queue
        if self._on_queue_saved is not None:
            self._on_queue_saved(queue)
        return True

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_back":
            queue = self.query_one("#dsub_queue", Input).value.strip()
            if queue and queue != self._remembered_queue:
                self._remember_queue(queue)
            self.app.pop_screen()
        elif event.button.id == "btn_submit":
            self.action_submit()

    def action_submit(self) -> None:
        if self._submitting or not self._apply_submission_fields():
            return
        if not self._remember_queue(self.job.dsub.queue):
            return
        self._submitting = True
        self._refresh_submit_state()
        self.query_one("#result", Static).update(tr("Submitting to Donau."))
        self.app.run_worker(partial(self._submit_job, self.job.model_copy(deep=True)), thread=True)

    def _submit_job(self, spec: JobSpec) -> None:
        worker = get_current_worker()
        app = self.app

        try:
            job_template_path(spec)
            result = DsubSubmitter().submit(spec)
        except Exception as exc:
            if not worker.is_cancelled:
                app.call_from_thread(self._submission_finished, None, str(exc))
        else:
            if not worker.is_cancelled:
                app.call_from_thread(self._submission_finished, result)

    def _submission_finished(
        self, result: Optional[SubmitResult], error: str = ""
    ) -> None:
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
        if result.background:
            msg = f"{tr(result.message)}\njob_dir: {result.job_dir}"
        self.query_one("#result", Static).update(msg)
        self.notify(msg.split("\n")[0], severity="information" if result.ok else "error")
        if result.ok:
            from af3_tui.screens.history import HistoryScreen

            self.app.switch_screen(HistoryScreen(self.job))
