"""Local job history and examples, grouped like the AlphaFold Server tab."""

from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import Screen
from textual.widgets import Button, Footer, Header, Input, Label, ListItem, ListView, Select, Static

from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.store import JobStore


class HistoryScreen(Screen):
    BINDINGS = [
        Binding("escape", "app.pop_screen", "Back"),
        Binding("r", "refresh", "Refresh"),
    ]

    CSS = """
    #history_filters { height: auto; margin-bottom: 1; }
    #history_search { width: 2fr; }
    #history_status { width: 1fr; }
    #page_size { width: 1fr; }
    #hist_main { height: 1fr; }
    #job_list { width: 1fr; border: solid $primary; }
    #job_detail { width: 1fr; border: solid $accent; padding: 1; }
    #history_paging { height: auto; }
    #page_info { width: 1fr; content-align: center middle; }
    """

    def __init__(self, job: JobSpec) -> None:
        super().__init__()
        self.job = job
        self.store = JobStore()
        self.submitter = DsubSubmitter(store=self.store)
        self._metas = []
        self._filtered = []
        self._page = 0
        self._page_size = 10
        self._selected_id: str | None = None

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static("Job history")
        with Horizontal(id="history_filters"):
            yield Input(placeholder="Search History", id="history_search")
            yield Select(
                [
                    ("All", "all"),
                    ("Completed", "completed"),
                    ("Saved draft", "saved_draft"),
                    ("In progress", "in_progress"),
                    ("Examples", "examples"),
                    ("Failed", "failed"),
                ],
                value="all",
                id="history_status",
            )
            yield Select(
                [(f"{size} per page", str(size)) for size in (10, 25, 50)],
                value="10",
                id="page_size",
            )
        with Horizontal(id="hist_main"):
            with Vertical():
                yield ListView(id="job_list")
                with Horizontal(id="history_paging"):
                    yield Button("Previous", id="btn_previous")
                    yield Static("0 of 0", id="page_info")
                    yield Button("Next", id="btn_next")
                with Horizontal():
                    yield Button("Refresh", id="btn_refresh")
                    yield Button("Clone to Compose", id="btn_clone", variant="primary")
                    yield Button("Back", id="btn_back")
            with Vertical(id="job_detail"):
                yield Static("Select a job", id="detail")
                yield Input(placeholder="New job name", id="rename_name")
                yield Button("Rename", id="btn_rename", disabled=True)
                yield Input(placeholder="Type job ID to delete", id="delete_confirm")
                yield Button("Delete selected job", id="btn_delete", variant="error", disabled=True)
        yield Footer()

    def on_mount(self) -> None:
        self.action_refresh()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "history_search":
            self._page = 0
            self.action_refresh()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "history_status":
            self._page = 0
            self.action_refresh()
        elif event.select.id == "page_size":
            try:
                self._page_size = int(str(event.value))
            except (TypeError, ValueError):
                self._page_size = 10
            self._page = 0
            self.action_refresh()

    @staticmethod
    def _category(status: str) -> str:
        if status in {"completed", "done"}:
            return "completed"
        if status in {"saved_draft", "prepared"}:
            return "saved_draft"
        if status == "example":
            return "examples"
        if status in {"submitted", "running", "queued"}:
            return "in_progress"
        if status in {"error", "failed", "submit_failed"}:
            return "failed"
        return "all"

    @staticmethod
    def _examples() -> list[dict]:
        specs = [
            JobSpec(
                name="example_protein",
                model_seeds=[1],
                entities=[
                    EntitySpec(
                        entity_type=EntityType.PROTEIN,
                        sequence="ACDEFGHIKLMNPQRSTVWY",
                    )
                ],
            ),
            JobSpec(
                name="example_protein_ligand",
                model_seeds=[1],
                entities=[
                    EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDEFGHIK"),
                    EntitySpec(entity_type=EntityType.LIGAND, ccd_code="ATP"),
                ],
            ),
        ]
        return [
            {
                "job_id": f"example-{spec.name}",
                "name": spec.name,
                "status": "example",
                "created_at": "Example",
                "spec": spec.model_dump(mode="json"),
                "paths": {},
            }
            for spec in specs
        ]

    def action_refresh(self) -> None:
        self._selected_id = None
        self.query_one("#rename_name", Input).value = ""
        self.query_one("#delete_confirm", Input).value = ""
        self.query_one("#btn_rename", Button).disabled = True
        self.query_one("#btn_delete", Button).disabled = True
        self.query_one("#detail", Static).update("Select a job")
        search = self.query_one("#history_search", Input).value.strip().casefold()
        status_widget = self.query_one("#history_status", Select)
        filter_status = "all" if status_widget.value is Select.BLANK else str(status_widget.value)
        jobs = self.store.list_jobs()
        refresh_errors = []
        for meta in jobs:
            if (
                meta.get("dsub_job_id")
                and str(meta.get("status", "")).lower()
                in {"submitted", "running", "queued", "waiting", "pending"}
            ):
                try:
                    donau_state = self.submitter.query_status(str(meta["dsub_job_id"]))
                    job_status = self.submitter.local_status(donau_state)
                    self.store.update_status(
                        self.store.job_dir_for(str(meta["job_id"])),
                        job_status,
                        extra={"donau_state": donau_state},
                    )
                    meta["status"] = job_status
                    meta["donau_state"] = donau_state
                except Exception as exc:
                    refresh_errors.append(f"{meta.get('job_id', '?')}: {exc}")
        if refresh_errors:
            self.notify(
                f"Could not refresh {len(refresh_errors)} Donau job status(es): "
                f"{refresh_errors[0]}",
                severity="warning",
            )
        jobs.extend(self._examples())
        self._filtered = [
            meta
            for meta in jobs
            if (filter_status == "all" or self._category(str(meta.get("status", ""))) == filter_status)
            and (
                not search
                or search in str(meta.get("name", "")).casefold()
                or search in str(meta.get("job_id", "")).casefold()
            )
        ]
        page_count = max(1, (len(self._filtered) + self._page_size - 1) // self._page_size)
        self._page = min(self._page, page_count - 1)
        start = self._page * self._page_size
        self._metas = self._filtered[start : start + self._page_size]
        lv = self.query_one("#job_list", ListView)
        lv.clear()
        for meta in self._metas:
            category = self._category(str(meta.get("status", "?"))).replace("_", " ")
            label = f"{meta.get('job_id', '?')}  [{category}]  {meta.get('name', '')}"
            lv.append(ListItem(Label(label)))
        shown_start = start + 1 if self._filtered else 0
        shown_end = min(start + len(self._metas), len(self._filtered))
        self.query_one("#page_info", Static).update(
            f"{shown_start}–{shown_end} of {len(self._filtered)}"
        )
        if not self._filtered:
            self.query_one("#detail", Static).update("No matching jobs.")

    def action_previous_page(self) -> None:
        self._page = max(0, self._page - 1)
        self.action_refresh()

    def action_next_page(self) -> None:
        page_count = max(1, (len(self._filtered) + self._page_size - 1) // self._page_size)
        self._page = min(page_count - 1, self._page + 1)
        self.action_refresh()

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        idx = event.list_view.index
        if idx is None or idx >= len(self._metas):
            return
        meta = self._metas[idx]
        self._selected_id = str(meta.get("job_id", ""))
        is_stored = self._category(str(meta.get("status", ""))) != "examples"
        self.query_one("#rename_name", Input).value = str(meta.get("name", ""))
        self.query_one("#delete_confirm", Input).value = ""
        self.query_one("#btn_rename", Button).disabled = not is_stored
        self.query_one("#btn_delete", Button).disabled = not is_stored
        paths = meta.get("paths") or {}
        lines = [
            f"job_id: {meta.get('job_id')}",
            f"name: {meta.get('name')}",
            f"status: {meta.get('status')}",
            f"Donau state: {meta.get('donau_state', 'not refreshed')}",
            f"created: {meta.get('created_at')}",
            f"dsub_job_id: {meta.get('dsub_job_id')}",
        ]
        for key in ("job_dir", "json", "script", "output"):
            if paths.get(key):
                lines.append(f"{key}: {paths[key]}")
        if meta.get("submit_output"):
            lines.extend(["--- submit output ---", str(meta["submit_output"])[:2000]])
        self.query_one("#detail", Static).update("\n".join(lines))

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_refresh":
            self.action_refresh()
        elif event.button.id == "btn_previous":
            self.action_previous_page()
        elif event.button.id == "btn_next":
            self.action_next_page()
        elif event.button.id == "btn_back":
            self.app.pop_screen()
        elif event.button.id == "btn_clone":
            self._clone()
        elif event.button.id == "btn_rename":
            self._rename_selected()
        elif event.button.id == "btn_delete":
            self._delete_selected()

    def _rename_selected(self) -> None:
        if self._selected_id is None:
            self.notify("Select a stored job first", severity="warning")
            return
        new_name = self.query_one("#rename_name", Input).value.strip()
        try:
            self.store.rename_job(self._selected_id, new_name)
        except Exception as exc:
            self.notify(f"Rename failed: {exc}", severity="error")
            return
        self.notify("Job renamed")
        self.action_refresh()

    def _delete_selected(self) -> None:
        if self._selected_id is None:
            self.notify("Select a stored job first", severity="warning")
            return
        confirmation = self.query_one("#delete_confirm", Input).value.strip()
        if confirmation != self._selected_id:
            self.notify("Type the exact job ID to confirm deletion", severity="warning")
            return
        try:
            self.store.delete_job(self._selected_id)
        except Exception as exc:
            self.notify(f"Delete failed: {exc}", severity="error")
            return
        self.notify("Job deleted")
        self.action_refresh()

    def _clone(self) -> None:
        lv = self.query_one("#job_list", ListView)
        idx = lv.index
        if idx is None or idx >= len(self._metas):
            self.notify("Select a job", severity="warning")
            return
        spec_data = self._metas[idx].get("spec")
        if not spec_data:
            self.notify("No spec stored on this job", severity="warning")
            return
        cloned = JobSpec.model_validate(spec_data)
        self.job.name = cloned.name
        self.job.entities = cloned.entities
        self.job.model_seeds = list(cloned.model_seeds)
        self.job.run_data_pipeline = cloned.run_data_pipeline
        self.job.run_inference = cloned.run_inference
        self.job.flag_overrides = dict(cloned.flag_overrides)
        self.job.dsub = cloned.dsub
        self.job.model_dir = cloned.model_dir
        self.notify(f"Cloned {cloned.name} into Compose")
        self.app.pop_screen()
