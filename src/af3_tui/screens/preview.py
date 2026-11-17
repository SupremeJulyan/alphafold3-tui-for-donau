"""Preview and submit screen."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Label, Static

from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.models import JobSpec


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
    #result { height: auto; }
    #preview_actions { height: auto; padding: 0 2; }
    #preview_nav { height: 3; }
    #preview_nav Button { width: 1fr; }
    #btn_submit { width: 1fr; }
    """

    def __init__(self, job: JobSpec) -> None:
        super().__init__()
        self.job = job

    def compose(self) -> ComposeResult:
        yield Header()
        with VerticalScroll(id="preview_body"):
            with Horizontal(classes="form-row"):
                yield Label("Job name")
                yield Input(value=self.job.name, id="job_name")
            with Horizontal(classes="form-row"):
                yield Label("Model seed (default: auto)")
                seeds = ",".join(str(seed) for seed in self.job.model_seeds)
                yield Input(value=seeds, id="model_seed", placeholder="Auto")
            yield Static(id="result")
        with Vertical(id="preview_actions"):
            with Horizontal(id="preview_nav"):
                yield Button("Back", id="btn_back")
                yield Button("Dry-run", id="btn_dry")
            yield Button("Confirm & submit", id="btn_submit", variant="success")
        yield Footer()

    def _apply_submission_fields(self) -> bool:
        name = self.query_one("#job_name", Input).value.strip()
        if not name:
            self.notify("Job name cannot be empty", severity="warning")
            return False

        raw_seeds = self.query_one("#model_seed", Input).value.strip()
        try:
            seeds = (
                []
                if raw_seeds.casefold() == "auto"
                else [int(value.strip()) for value in raw_seeds.split(",") if value.strip()]
            )
        except ValueError:
            self.notify("Model seed must be an integer or comma-separated integers", severity="error")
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
