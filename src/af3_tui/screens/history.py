"""Local job history and examples, grouped like the AlphaFold Server tab."""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from threading import Lock

from textual import work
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
        self.store = (
            JobStore(root=Path(job.jobs_root).expanduser())
            if job.jobs_root
            else JobStore()
        )
        self.submitter = DsubSubmitter(store=self.store)
        self._metas = []
        self._filtered = []
        self._page = 0
        self._page_size = 10
        self._selected_id: str | None = None
        self._last_status_error: str | None = None
        self._status_sync_lock = Lock()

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
        self._sync_donau_statuses()
        self.set_interval(15, self._sync_donau_statuses)
        self.set_interval(1, self._update_elapsed_rows)
        self.set_interval(5, self._refresh_selected_detail)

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
        selected_id = self._selected_id
        search = self.query_one("#history_search", Input).value.strip().casefold()
        status_widget = self.query_one("#history_status", Select)
        filter_status = "all" if status_widget.value is Select.BLANK else str(status_widget.value)
        jobs = self.store.list_jobs()
        jobs.extend(self._examples())
        self._filtered = [
            meta
            for meta in jobs
            if (filter_status == "all" or self._category(str(meta.get("status", ""))) == filter_status)
            and (
                not search
                or search in str(meta.get("name", "")).casefold()
                or search in str(meta.get("job_id", "")).casefold()
                or search in str(meta.get("dsub_job_id", "")).casefold()
            )
        ]
        page_count = max(1, (len(self._filtered) + self._page_size - 1) // self._page_size)
        self._page = min(self._page, page_count - 1)
        start = self._page * self._page_size
        self._metas = self._filtered[start : start + self._page_size]
        lv = self.query_one("#job_list", ListView)
        lv.clear()
        for meta in self._metas:
            lv.append(ListItem(Label(self._row_label(meta))))
        shown_start = start + 1 if self._filtered else 0
        shown_end = min(start + len(self._metas), len(self._filtered))
        self.query_one("#page_info", Static).update(
            f"{shown_start}–{shown_end} of {len(self._filtered)}"
        )
        selected_index = next(
            (
                index
                for index, meta in enumerate(self._metas)
                if str(meta.get("job_id", "")) == selected_id
            ),
            None,
        )
        if selected_index is None:
            message = "No matching jobs." if not self._filtered else "Select a job"
            self._clear_selection(message)
        else:
            meta = self._metas[selected_index]
            self._selected_id = selected_id
            self._set_selection_controls(meta, update_inputs=False)
            self._render_detail(meta)
            lv.index = selected_index

    @staticmethod
    def _parse_time(value: object) -> datetime | None:
        if not isinstance(value, str) or not value:
            return None
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed

    @staticmethod
    def _format_duration(seconds: int) -> str:
        hours, remainder = divmod(max(seconds, 0), 3600)
        minutes, seconds = divmod(remainder, 60)
        return f"{hours:02}:{minutes:02}:{seconds:02}"

    def _elapsed_seconds(self, meta: dict) -> int | None:
        status = self._category(str(meta.get("status", "")))
        wallclock = meta.get("job_wallclock_duration")
        if status in {"completed", "failed"} and wallclock is not None:
            try:
                return max(0, int(float(wallclock)))
            except (TypeError, ValueError):
                pass

        start = self._parse_time(meta.get("scheduler_start_time"))
        if status == "in_progress":
            if start is None:
                return None
            return max(0, int((datetime.now(timezone.utc) - start).total_seconds()))

        end = self._parse_time(meta.get("scheduler_end_time"))
        if start is not None and end is not None:
            return max(0, int((end - start).total_seconds()))
        if status in {"completed", "failed"}:
            submitted = self._parse_time(meta.get("submitted_at") or meta.get("created_at"))
            updated = self._parse_time(meta.get("updated_at"))
            if submitted is not None and updated is not None:
                return max(0, int((updated - submitted).total_seconds()))
        return None

    def _row_label(self, meta: dict) -> str:
        status = str(meta.get("status", ""))
        category = self._category(status)
        labels = {
            "completed": "Succeeded",
            "in_progress": "In progress",
            "failed": "Failed",
            "saved_draft": "Saved draft",
            "examples": "Example",
        }
        status_label = labels.get(category, status.replace("_", " ").title() or "Unknown")
        if category in {"in_progress", "completed", "failed"}:
            elapsed = self._elapsed_seconds(meta)
            if elapsed is None:
                waiting_states = {"SUBMITTED", "PENDING", "WAITING", "QUEUED", "SUSPENDED"}
                waiting = (
                    not meta.get("scheduler_start_time")
                    and category == "in_progress"
                    and (
                        status.lower() in {"submitted", "queued", "waiting", "pending"}
                        or str(meta.get("donau_state", "")).upper() in waiting_states
                    )
                )
                elapsed_label = "Waiting" if waiting else "—"
            else:
                elapsed_label = self._format_duration(elapsed)
        else:
            elapsed_label = "—"
        job_id = meta.get("dsub_job_id") or meta.get("job_id", "?")
        return f"{meta.get('name', '')}  |  {job_id}  |  {status_label}  |  {elapsed_label}"

    def _set_selection_controls(self, meta: dict, *, update_inputs: bool) -> None:
        is_stored = self._category(str(meta.get("status", ""))) != "examples"
        if update_inputs:
            self.query_one("#rename_name", Input).value = str(meta.get("name", ""))
            self.query_one("#delete_confirm", Input).value = ""
        self.query_one("#btn_rename", Button).disabled = not is_stored
        self.query_one("#btn_delete", Button).disabled = not is_stored

    def _clear_selection(self, message: str) -> None:
        self._selected_id = None
        self.query_one("#rename_name", Input).value = ""
        self.query_one("#delete_confirm", Input).value = ""
        self.query_one("#btn_rename", Button).disabled = True
        self.query_one("#btn_delete", Button).disabled = True
        self.query_one("#detail", Static).update(message)

    def _stdout_path(self, meta: dict) -> Path | None:
        job_id = str(meta.get("job_id", ""))
        if not job_id:
            return None
        job_dir = self.store.job_dir_for(job_id).resolve()
        root = self.store.root.resolve()
        if job_dir.parent != root:
            return None
        dsub_job_id = meta.get("dsub_job_id")
        dsub_spec = (meta.get("spec") or {}).get("dsub") or {}
        stdout = str(dsub_spec.get("stdout") or "out.log")
        if "%J" in stdout:
            if not dsub_job_id:
                return None
            stdout = stdout.replace("%J", str(dsub_job_id))
        path = Path(stdout)
        if not path.is_absolute():
            path = job_dir / path
        path = path.resolve()
        if not path.is_relative_to(job_dir):
            return None
        return path

    @staticmethod
    def _tail_file(path: Path, line_count: int = 10) -> str:
        with path.open("rb") as stream:
            position = stream.seek(0, 2)
            blocks = []
            line_total = 0
            while position > 0 and line_total <= line_count:
                size = min(4096, position)
                position -= size
                stream.seek(position)
                block = stream.read(size)
                blocks.append(block)
                line_total += block.count(b"\n")
        contents = b"".join(reversed(blocks)).decode("utf-8", errors="replace")
        return "\n".join(contents.splitlines()[-line_count:])

    def _render_detail(self, meta: dict) -> None:
        category = self._category(str(meta.get("status", "")))
        if category == "completed":
            output = (meta.get("paths") or {}).get("output")
            self.query_one("#detail", Static).update(
                f"Output path:\n{output or 'Unavailable'}"
            )
            return
        if category in {"in_progress", "failed"}:
            if category == "failed" and not meta.get("dsub_job_id") and meta.get("submit_output"):
                lines = str(meta["submit_output"]).splitlines()[-10:]
                self.query_one("#detail", Static).update("Submission output:\n" + "\n".join(lines))
                return
            path = self._stdout_path(meta)
            if path is None:
                message = "stdout log path is unavailable."
            else:
                try:
                    tail = self._tail_file(path)
                    message = f"{path}\nLast 10 lines:\n{tail or '(log is empty)'}"
                except OSError as exc:
                    message = f"Could not read stdout log {path}: {exc}"
            self.query_one("#detail", Static).update(message)
            return
        self.query_one("#detail", Static).update("Select a submitted job to view details.")

    def _refresh_selected_detail(self) -> None:
        if self._selected_id is None:
            return
        meta = next(
            (item for item in self._metas if str(item.get("job_id", "")) == self._selected_id),
            None,
        )
        if meta is not None and self._category(str(meta.get("status", ""))) == "in_progress":
            self._render_detail(meta)

    def _update_elapsed_rows(self) -> None:
        lv = self.query_one("#job_list", ListView)
        for item, meta in zip(lv.children, self._metas):
            item.query_one(Label).update(self._row_label(meta))

    @work(thread=True, name="history-status-sync")
    def _sync_donau_statuses(self) -> None:
        if not self._status_sync_lock.acquire(blocking=False):
            return
        try:
            self._query_and_sync_donau_statuses()
        finally:
            self._status_sync_lock.release()

    def _query_and_sync_donau_statuses(self) -> None:
        changed = False
        errors = []
        active_statuses = {"submitted", "running", "queued", "waiting", "pending"}
        for meta in self.store.list_jobs():
            dsub_job_id = meta.get("dsub_job_id")
            if not dsub_job_id or str(meta.get("status", "")).lower() not in active_statuses:
                continue
            try:
                info = self.submitter.query_job_info(str(dsub_job_id))
                state = info["state"]
                status = self.submitter.local_status(state)
                extra = {"donau_state": state}
                for field, key in (
                    ("start_time", "scheduler_start_time"),
                    ("end_time", "scheduler_end_time"),
                    ("wallclock_duration", "job_wallclock_duration"),
                ):
                    if field == "wallclock_duration" and status == "in_progress":
                        continue
                    if info.get(field) is not None:
                        extra[key] = info[field]
                if meta.get("status") != status or any(
                    meta.get(key) != value for key, value in extra.items()
                ):
                    self.store.update_status(
                        self.store.job_dir_for(str(meta["job_id"])),
                        status,
                        extra=extra,
                    )
                    changed = True
            except Exception as exc:
                errors.append(f"{meta.get('job_id', '?')}: {exc}")
        self.app.call_from_thread(self._status_sync_finished, changed, errors)

    def _status_sync_finished(self, changed: bool, errors: list[str]) -> None:
        if changed:
            self.action_refresh()
        if errors:
            message = f"Could not refresh {len(errors)} Donau job status(es): {errors[0]}"
            if message != self._last_status_error:
                self.notify(message, severity="warning")
            self._last_status_error = message
        else:
            self._last_status_error = None

    def action_previous_page(self) -> None:
        self._page = max(0, self._page - 1)
        self.action_refresh()

    def action_next_page(self) -> None:
        page_count = max(1, (len(self._filtered) + self._page_size - 1) // self._page_size)
        self._page = min(page_count - 1, self._page + 1)
        self.action_refresh()

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        self._select_index(event.list_view.index)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        self._select_index(event.list_view.index)

    def _select_index(self, index: int | None) -> None:
        if index is None or index >= len(self._metas):
            return
        meta = self._metas[index]
        job_id = str(meta.get("job_id", ""))
        update_inputs = job_id != self._selected_id
        self._selected_id = job_id
        self._set_selection_controls(meta, update_inputs=update_inputs)
        self._render_detail(meta)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_refresh":
            self.action_refresh()
            self._sync_donau_statuses()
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
