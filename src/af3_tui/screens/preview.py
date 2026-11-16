"""Preview and submit screen."""

from __future__ import annotations

import json

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Static

from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.json_builder import build_af3_dict
from af3_tui.backend.models import JobSpec
from af3_tui.backend.script import build_cli_args, render_job_run_sh


class PreviewScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("s", "submit", "Submit"),
        Binding("d", "dry_run", "Dry-run"),
    ]

    CSS = """
    #preview_body { height: 1fr; padding: 1 2; }
    #summary { border: solid $primary; padding: 1; margin-bottom: 1; }
    #json_preview, #script_preview {
      border: solid $accent;
      padding: 1;
      margin-bottom: 1;
      height: auto;
      max-height: 18;
    }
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
            yield Static("Preview job", id="title")
            yield Static(id="summary")
            yield Static("Input JSON (alphafold3)", classes="label")
            yield Static(id="json_preview")
            yield Static("job_run.sh (excerpt)", classes="label")
            yield Static(id="script_preview")
            yield Static(id="result")
        with Vertical(id="preview_actions"):
            with Horizontal(id="preview_nav"):
                yield Button("Back", id="btn_back")
                yield Button("Dry-run", id="btn_dry")
            yield Button("Confirm & submit", id="btn_submit", variant="success")
        yield Footer()

    def on_mount(self) -> None:
        self._populate_preview()

    def _populate_preview(self) -> None:
        self.job.ensure_seed()
        lines = [
            f"Name: {self.job.name}",
            f"Entities: {len(self.job.entities)}",
            f"Tokens (est.): {self.job.total_tokens()}",
            f"Seeds: {self.job.model_seeds}",
            f"Data pipeline: {self.job.run_data_pipeline}",
            f"Inference: {self.job.run_inference}",
            f"Model dir: {self.job.model_dir}",
            f"Queue: {self.job.dsub.queue}  N={self.job.dsub.nprocs} nn={self.job.dsub.nnodes}",
        ]
        for i, e in enumerate(self.job.entities):
            lines.append(f"  [{i}] {e.label()}")
        self.query_one("#summary", Static).update("\n".join(lines))

        try:
            data = build_af3_dict(self.job)
            # Truncate MSA-like fields for display
            shown = json.dumps(data, indent=2)
            if len(shown) > 4000:
                shown = shown[:4000] + "\n… (truncated)"
            self.query_one("#json_preview", Static).update(shown)
        except Exception as exc:
            self.query_one("#json_preview", Static).update(f"ERROR: {exc}")

        try:
            script = render_job_run_sh(self.job)
            self.query_one("#script_preview", Static).update(script)
            _ = build_cli_args(
                self.job,
                json_path="./input/x.json",
                output_dir="./output",
                model_dir=self.job.model_dir or "",
            )
        except Exception as exc:
            self.query_one("#script_preview", Static).update(f"ERROR: {exc}")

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
