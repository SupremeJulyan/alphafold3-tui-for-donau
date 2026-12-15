"""Local job history and examples, grouped like the AlphaFold Server tab."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from threading import Lock

from textual import work
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.worker import Worker, WorkerState, get_current_worker
from textual.widgets import Button, Header, Input, Label, ListItem, ListView, Select, Static, TextArea
from rich.table import Table

from af3_tui.backend.bh_receipts import recover_bh_receipts
from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.exporter import export_job_archive, export_output_directory
from af3_tui.backend.json_builder import import_any_json
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec, job_name_error
from af3_tui.backend.store import JobStore, editable_job_spec
from af3_tui.backend.timing import TIMING_LINE
from af3_tui.i18n import tr


PHASE_LABELS = {
    "in_progress": "In progress",
    "searching": "Searching",
    "inferring": "Running inference",
}
HISTORY_STATUSES = (
    ("Completed", "completed"),
    ("Saved draft", "saved_draft"),
    *((label, phase) for phase, label in PHASE_LABELS.items()),
    ("Failed", "failed"),
)


class RenameJobScreen(ModalScreen[str]):
    """Prompt for a new job name (Server: Rename in the row menu)."""


    CSS = """
    RenameJobScreen { align: center middle; }
    #rename_job_dialog { width: 52; height: auto; border: solid $primary; padding: 1 2; }
    #rename_job_title { height: auto; margin-bottom: 1; }
    #rename_job_actions { height: auto; align-horizontal: right; }
    #rename_job_actions Button { margin-left: 1; }
    """

    def __init__(self, current: str) -> None:
        super().__init__()
        self.current = current

    def compose(self) -> ComposeResult:
        with Vertical(id="rename_job_dialog"):
            yield Label(tr("Rename job"), id="rename_job_title")
            yield Input(value=self.current, id="rename_job_input")
            with Horizontal(id="rename_job_actions"):
                yield Button(tr("Discard"), id="btn_rename_job_cancel")
                yield Button(tr("Rename"), id="btn_rename_job_confirm")

    def on_mount(self) -> None:
        self.query_one("#rename_job_input", Input).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_rename_job_cancel":
            self.dismiss("")
        elif event.button.id == "btn_rename_job_confirm":
            name = self.query_one("#rename_job_input", Input).value
            error = job_name_error(name)
            if error:
                self.notify(tr(error), severity="warning")
                return
            self.dismiss(name)

    def action_cancel(self) -> None:
        self.dismiss("")


class DeleteJobConfirmScreen(ModalScreen[bool]):
    """Ask for confirmation before deleting one stored job."""


    CSS = """
    DeleteJobConfirmScreen { align: center middle; }
    #delete_job_confirm { width: 56; height: auto; border: solid $primary; padding: 1 2; }
    #delete_job_confirm_message { height: auto; margin-bottom: 1; }
    #delete_job_confirm_actions { height: auto; align-horizontal: right; }
    #delete_job_confirm_actions Button { margin-left: 1; }
    """

    def __init__(self, job_label: str) -> None:
        super().__init__()
        self.job_label = job_label

    def compose(self) -> ComposeResult:
        with Vertical(id="delete_job_confirm"):
            yield Label(
                tr("Remove {job_label} from history? Files will be kept.", job_label=self.job_label),
                id="delete_job_confirm_message",
            )
            with Horizontal(id="delete_job_confirm_actions"):
                yield Button(tr("Discard"), id="btn_delete_job_cancel")
                yield Button(tr("Delete"), id="btn_delete_job_confirm")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_delete_job_cancel":
            self.dismiss(False)
        elif event.button.id == "btn_delete_job_confirm":
            self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class HistoryScreen(Screen):

    CSS = """
    #history_filters { height: auto; margin-bottom: 1; }
    #history_search { width: 2fr; height: 3; }
    #history_status { width: 1fr; }
    #page_size { width: 1fr; }
    HistoryScreen SelectCurrent, HistoryScreen SelectOverlay { border: round $primary; }
    #history_activity { height: 1; color: $text-muted; }
    #hist_main { height: 1fr; }
    #history_sidebar { width: 2fr; min-width: 42; }
    #job_list { width: 1fr; border: solid $primary; padding: 0 1; }
    #job_detail { width: 3fr; border: solid $primary; padding: 1; }
    #status_panel { height: 1fr; min-height: 3; }
    HistoryScreen.completed-job #status_panel { height: 15%; min-height: 5; }
    #result { width: 1fr; height: 1fr; min-height: 3; border: solid $primary; padding: 0 1; }
    #detail { height: 4fr; border: solid $primary; }
    HistoryScreen.completed-job #detail { height: 25%; border: solid $primary; }
    HistoryScreen.completed-job #information_scroll { display: block; }
    #information_scroll { display: none; height: 1fr; border: solid $primary; }
    #information { height: auto; }
    #history_paging { height: auto; }
    .history_actions { height: auto; }
    .history_actions Button { width: 1fr; min-width: 8; }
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
        self._history_snapshot: list[dict] = []
        self._activity_workers: dict[Worker, str] = {}
        self._metas = []
        self._filtered = []
        self._page = 0
        self._page_size = 10
        self._selected_id: str | None = None
        self._last_status_error: str | None = None
        self._status_sync_lock = Lock()
        self._detail_text: str | None = None
        self._detail_request: dict | None = None
        self._detail_key: tuple[str, str, str, str] | None = None
        self._detail_loading = False
        self._exporting = False
        self._information_cache: dict[str, tuple[Path, int, int, Table]] = {}

    def compose(self) -> ComposeResult:
        yield Header()
        yield Static(tr("Job history"))
        with Horizontal(id="history_filters"):
            yield Input(placeholder=tr("Search jobs"), id="history_search")
            yield Select(
                [
                    (tr("All states"), "all"),
                    *((tr(label), value) for label, value in HISTORY_STATUSES),
                ],
                value="all",
                id="history_status",
            )

            yield Select(
                [(f"{size} rows", str(size)) for size in (10, 25, 50)],
                value="10",
                id="page_size",
            )
        yield Static("", id="history_activity", markup=False)
        with Horizontal(id="hist_main"):
            with Vertical(id="history_sidebar"):
                yield ListView(id="job_list")
                with Horizontal(id="history_paging"):
                    yield Button(tr("Prev"), id="btn_previous")
                    yield Static("0 of 0", id="page_info")
                    yield Button(tr("Next"), id="btn_next")
                with Horizontal(classes="history_actions"):
                    yield Button(tr("Delete"), id="btn_delete")
                    yield Button(tr("Export ZIP"), id="btn_export", disabled=True)
                    yield Button(tr("Prepare again"), id="btn_clone")
                with Horizontal(classes="history_actions"):
                    yield Button(tr("Rename job"), id="btn_rename")
                    yield Button(tr("Stop job"), id="btn_stop_job", disabled=True)
                    yield Button(tr("Back"), id="btn_back")
                    yield Button(tr("Refresh"), id="btn_refresh")
            with Vertical(id="job_detail"):
                with Horizontal(id="status_panel"):
                    yield Static(tr("Select a job to see results."), id="result")
                yield TextArea(
                    tr("Select a job to view its log."), id="detail", read_only=True, soft_wrap=True
                )
                with VerticalScroll(id="information_scroll"):
                    yield Static(tr("Select a job to see information."), id="information")

    def on_mount(self) -> None:
        self._reload_history()
        self._sync_donau_statuses()
        self.set_interval(5, self._sync_donau_statuses)

    def on_worker_state_changed(self, event: Worker.StateChanged) -> None:
        worker = event.worker
        if worker.node is not self:
            return
        label = {
            "history-export": "Exporting ZIP…",
        }.get(worker.group)
        if label is None:
            return
        if event.state in (WorkerState.PENDING, WorkerState.RUNNING):
            self._activity_workers[worker] = label
        else:
            self._activity_workers.pop(worker, None)
        active = dict.fromkeys(self._activity_workers.values())
        self.query_one("#history_activity", Static).update(" · ".join(tr(item) for item in active))

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "history_search":
            self._page = 0
            self._render_history()

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "history_status":
            self._page = 0
            self._render_history()
        elif event.select.id == "page_size":
            try:
                self._page_size = int(str(event.value))
            except (TypeError, ValueError):
                self._page_size = 10
            self._page = 0
            self._render_history()

    @staticmethod
    def _category(status: str) -> str:
        if status in {"completed", "done"}:
            return "completed"
        if status in {"saved_draft", "prepared"}:
            return "saved_draft"
        if status == "example":
            return "examples"
        if status in {"submitted", "running", "queued", "in_progress", "pending", "waiting"}:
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

    @staticmethod
    def _job_phase(meta: dict) -> str:
        spec = meta.get("spec") or {}
        if spec.get("af3_version") != "bh":
            return "in_progress"
        if spec.get("run_inference") is False:
            return "searching"
        waiting_for_search = not meta.get("dsub_job_id") and (
            meta.get("workflow_log") or meta.get("preparation_dsub_job_id")
        )
        return "searching" if waiting_for_search else "inferring"

    def _history_jobs(self) -> list[dict]:
        return [
            {**meta, "phase": self._job_phase(meta)}
            if self._category(str(meta.get("status", ""))) == "in_progress" else meta
            for meta in self.store.list_jobs(summary_only=True)
        ]

    def _display_category(self, meta: dict) -> str:
        category = self._category(str(meta.get("status", "")))
        if category == "in_progress":
            return meta.get("phase") or self._job_phase(meta)
        return category

    def action_refresh(self) -> None:
        self._reload_history()
        self._sync_donau_statuses(recover=True)

    def _reload_history(self) -> None:
        self._detail_request = None
        self._load_history(refresh_detail=True)

    @work(thread=True, exclusive=True, group="history-load")
    def _load_history(self, *, refresh_detail: bool = False) -> None:
        worker = get_current_worker()
        try:
            jobs = self._history_jobs()
        except (OSError, ValueError) as exc:
            if not worker.is_cancelled:
                self.app.call_from_thread(self.notify, f"Could not load history: {exc}", severity="error")
            return

        def apply_snapshot() -> None:
            if not worker.is_cancelled:
                self._history_snapshot = jobs
                self._render_history()
                selected = self._selected_meta()
                if refresh_detail and selected is not None:
                    self._render_detail(selected)

        if not worker.is_cancelled:
            self.app.call_from_thread(apply_snapshot)

    def _render_history(self) -> None:
        selected_id = self._selected_id
        search = self.query_one("#history_search", Input).value.strip().casefold()
        status_widget = self.query_one("#history_status", Select)
        filter_status = status_widget.value if isinstance(status_widget.value, str) else "all"
        self._filtered = [
            meta
            for meta in self._history_snapshot
            if (filter_status == "all" or self._display_category(meta) == filter_status)
            and (
                not search
                or search in str(meta.get("name", "")).casefold()
                or search in str(meta.get("job_id", "")).casefold()
                or search in str(meta.get("dsub_job_id", "")).casefold()
                or search in str(meta.get("preparation_dsub_job_id", "")).casefold()
            )
        ]
        page_count = max(1, (len(self._filtered) + self._page_size - 1) // self._page_size)
        self._page = min(self._page, page_count - 1)
        start = self._page * self._page_size
        self._metas = self._filtered[start : start + self._page_size]
        lv = self.query_one("#job_list", ListView)
        existing_ids = [
            str(meta.get("job_id", "")) for meta in getattr(self, "_rendered_metas", [])
        ]
        current_ids = [str(meta.get("job_id", "")) for meta in self._metas]
        if existing_ids != current_ids:
            lv.clear()
            for meta in self._metas:
                lv.append(ListItem(Label(self._row_label(meta))))
            self._rendered_metas = list(self._metas)
        else:
            for item, meta in zip(lv.children, self._metas):
                label = next(iter(item.query(Label)), None)
                if label is not None:
                    label.update(self._row_label(meta))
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
            message = (
                tr("No jobs found.") if not self._filtered else tr("Select a job to view its log.")
            )
            self._clear_selection(message)
        else:
            meta = self._metas[selected_index]
            self._selected_id = selected_id
            self._set_detail_refresh_enabled(meta)
            self._render_detail(meta, open_log=False)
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

    def _elapsed_seconds(self, meta: dict, log_text: str = "") -> int | None:
        status = self._category(str(meta.get("status", "")))
        if status in {"completed", "failed"}:
            lines = log_text.splitlines()
            lines.append(str(meta.get("timing_summary") or ""))
            for line in reversed(lines):
                summary = TIMING_LINE.fullmatch(line.strip())
                if summary:
                    return int(summary[1]) if summary[1] is not None else None
                # Older jobs logged the Bash time output.
                match = re.fullmatch(r"real[ \t]+([0-9]+(?:\.[0-9]+)?)", line.strip())
                if match:
                    return int(match[1].split(".", 1)[0])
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
            "failed": "Failed",
            **PHASE_LABELS,
            "saved_draft": "Saved draft",
            "examples": "Example",
        }
        label = labels.get(self._display_category(meta), status.replace("_", " ").title() or "Unknown")
        status_label = tr(label)
        if category == "in_progress":
            elapsed_label = "—"
            if not meta.get("scheduler_start_time") and (
                status.lower() in {"submitted", "queued", "waiting", "pending"}
                or str(meta.get("donau_state", "")).upper()
                in {"SUBMITTED", "PENDING", "WAITING", "QUEUED", "SUSPENDED"}
            ):
                elapsed_label = tr("Waiting")
        elif category in {"completed", "failed"}:
            elapsed = self._elapsed_seconds(meta)
            elapsed_label = self._format_duration(elapsed) if elapsed is not None else "—"
        else:
            elapsed_label = "—"
        job_id = (
            meta.get("dsub_job_id") or meta.get("preparation_dsub_job_id") or meta.get("job_id", "?")
        )
        name = meta.get("name", "")
        if (meta.get("spec") or {}).get("run_inference") is False:
            name = f"{name} ({tr('Data preparation')})"
        return f"{name} {job_id} {status_label} {elapsed_label}"

    def _can_export(self, meta: dict) -> bool:
        try:
            export_output_directory(self.store.job_dir_for(str(meta.get("job_id") or "")), meta)
        except (OSError, ValueError):
            return False
        return True

    def _set_detail_refresh_enabled(self, meta: dict) -> None:
        category = self._category(str(meta.get("status", "")))
        self.query_one("#btn_stop_job", Button).disabled = not (
            category == "in_progress"
            and bool(meta.get("dsub_job_id") or meta.get("preparation_dsub_job_id"))
        )
        self.query_one("#btn_export", Button).disabled = self._exporting or not self._can_export(meta)

    def _clear_selection(self, message: str) -> None:
        self._selected_id = None
        self._detail_request = None
        self._information_cache.clear()
        self._detail_key = None
        self.remove_class("completed-job")
        self._detail_text = message
        self.query_one("#btn_stop_job", Button).disabled = True
        self.query_one("#btn_export", Button).disabled = True
        self.query_one("#detail", TextArea).load_text(message)
        result = self.query_one("#result", Static)
        result.remove_class("success", "failed", "running")
        result.update(tr("Select a job to see results."))
        self.query_one("#information", Static).update(
            tr("Select a job to see information.")
        )

    def _stdout_path(self, meta: dict) -> Path | None:
        job_id = str(meta.get("job_id", ""))
        if not job_id:
            return None
        job_dir = self.store.job_dir_for(job_id).resolve()
        root = self.store.root.resolve()
        if job_dir.parent != root:
            return None
        dsub_job_id = meta.get("dsub_job_id")
        spec = meta.get("spec") or {}
        if meta.get("bh_log_dir"):
            log_root = (Path.home() / "jobs" / "lx-run").resolve()
            log_dir = Path(meta["bh_log_dir"]).resolve()
            path = (log_dir / "stdout.log").resolve()
            return path if log_dir.parent == log_root and path.parent == log_dir else None
        bh_inference = spec.get("af3_version") == "bh" and spec.get("run_inference", True)
        preparation_id = meta.get("preparation_dsub_job_id")
        if bh_inference and not dsub_job_id and preparation_id:
            for candidate in self.store.list_jobs(include_hidden=True, summary_only=True):
                if (
                    str(candidate.get("dsub_job_id")) == str(preparation_id)
                    and (candidate.get("spec") or {}).get("run_inference") is False
                ):
                    return self._stdout_path(candidate)
        # Older BH jobs wrote stdout under the launcher's request directory.
        if bh_inference and meta.get("submission_method") != "dsub":
            scheduler_id = str(dsub_job_id or "")
            if not re.fullmatch(r"[0-9]+", scheduler_id):
                return None
            log_root = (Path.home() / "jobs" / "lx-run").resolve()
            log_dir = (log_root / scheduler_id).resolve()
            for line in str(meta.get("submit_output") or "").splitlines():
                try:
                    response = json.loads(line)
                except (ValueError, TypeError):
                    continue
                if isinstance(response, dict) and response.get("directory"):
                    candidate = Path(str(response["directory"])).expanduser().resolve()
                    if candidate.parent == log_root:
                        log_dir = candidate
                        break
            path = (log_dir / "stdout.log").resolve()
            if log_dir.parent != log_root or path.parent != log_dir:
                return None
            return path

        dsub_spec = spec.get("dsub") or {}
        stdout = str(dsub_spec.get("stdout") or "out.log")
        if "%J" in stdout:
            if not dsub_job_id:
                return None
            stdout = stdout.replace("%J", str(dsub_job_id))
        path = Path(stdout)
        if not path.is_absolute():
            path = job_dir / path
        path = path.resolve()
        if not path.is_relative_to(job_dir) or (not spec and not path.is_file()):
            return None
        return path

    @staticmethod
    def _tail_file(path: Path, line_count: int = 10, max_bytes: int = 262144) -> str:
        with path.open("rb") as stream:
            position = stream.seek(0, 2)
            blocks = []
            line_total = 0
            read_total = 0
            while position > 0 and line_total <= line_count and read_total < max_bytes:
                size = min(4096, position, max_bytes - read_total)
                position -= size
                stream.seek(position)
                block = stream.read(size)
                blocks.append(block)
                line_total += block.count(b"\n")
                read_total += size
        contents = b"".join(reversed(blocks)).decode("utf-8", errors="replace")
        return "\n".join(contents.splitlines()[-line_count:])

    def _render_detail(self, meta: dict, *, open_log: bool = True) -> None:
        category = self._category(str(meta.get("status", "")))
        key = (
            str(meta.get("job_id", "")), category, str(meta.get("timing_summary") or ""),
            str(meta.get("bh_log_dir") or ""),
        )
        if key != self._detail_key:
            self.set_class(category == "completed", "completed-job")
            self._detail_key = key
            self._detail_request = None
            self._information_cache.clear()
            message = {
                "in_progress": "Select the job to open its log.",
                "completed": "Select the job to open its log.",
                "failed": "Select the job to open its log.",
            }.get(category, "Select a job to view its log.")
            self._detail_text = tr(message)
            self.query_one("#detail", TextArea).load_text(self._detail_text)
            self.query_one("#information", Static).update("")
        if not open_log:
            if self._detail_request is None:
                self._render_result(meta, category)
            return
        if self._detail_request is not None:
            return
        self._detail_request = meta
        self._detail_text = tr("Reading job log…")
        self.query_one("#detail", TextArea).load_text(self._detail_text)
        if not self._detail_loading:
            self._detail_loading = True
            self._load_detail(meta)

    @work(thread=True, group="history-detail")
    def _load_detail(self, meta: dict) -> None:
        category = self._category(str(meta.get("status", "")))
        try:
            text = self._log_text(meta, category)
            information = self._completed_information(meta) if category == "completed" else ""
            prepared = (
                self._output_data_path(meta)
                if category == "completed" and (meta.get("spec") or {}).get("run_inference") is False
                else None
            )
        except Exception as exc:
            text, information, prepared = f"Could not load job detail: {exc}", "", None
        if not get_current_worker().is_cancelled:
            self.app.call_from_thread(self._apply_detail, meta, category, text, information, prepared)

    def _apply_detail(
        self, meta: dict, category: str, text: str, information: Table | str, prepared: Path | None
    ) -> None:
        self._detail_loading = False
        if self._detail_request is not meta:
            if self._detail_request is not None:
                self._detail_loading = True
                self._load_detail(self._detail_request)
            return
        if text != self._detail_text:
            self._detail_text = text
            self.query_one("#detail", TextArea).load_text(text)
        self._render_result(meta, category, prepared, text)
        widget = self.query_one("#information", Static)
        if widget.content != information:
            widget.update(information)

    def _completed_information(self, meta: dict) -> Table | str:
        job_id = str(meta.get("job_id", ""))
        cached = self._information_cache.get(job_id)
        if cached is not None:
            path, mtime, size, table = cached
            try:
                stat = path.stat()
            except OSError:
                self._information_cache.pop(job_id, None)
            else:
                if (stat.st_mtime_ns, stat.st_size) == (mtime, size):
                    return table
        path = self._output_data_path(meta)
        if path is None:
            return "Completed job output data was not found."
        try:
            stat = path.stat()
            with path.open("r", encoding="utf-8") as stream:
                output_data = json.load(stream)
        except (OSError, ValueError) as exc:
            return f"Could not read job output information: {exc}"
        if not isinstance(output_data, dict):
            return "Job output data has an unexpected format."
        table = self._information_table(output_data, path.parent)
        self._information_cache[job_id] = (path, stat.st_mtime_ns, stat.st_size, table)
        if len(self._information_cache) > 8:
            self._information_cache.pop(next(iter(self._information_cache)))
        return table

    def _log_text(self, meta: dict, category: str) -> str:
        text = self._scheduler_log_text(meta, category)
        summary = str(meta.get("timing_summary") or "")
        if TIMING_LINE.fullmatch(summary) and summary not in text.splitlines():
            return f"{text.rstrip()}\n{summary}"
        return text

    def _scheduler_log_text(self, meta: dict, category: str) -> str:
        if category == "examples":
            return "Example job — choose Clone and reuse to duplicate it."
        if category == "saved_draft":
            return "Saved draft — this job has not been submitted yet."
        if category == "failed" and not meta.get("dsub_job_id") and meta.get("submit_output"):
            lines = str(meta["submit_output"]).splitlines()[-10:]
            return "Submission output:\n" + "\n".join(lines)
        path = self._stdout_path(meta)
        if path is None:
            return "stdout log path is unavailable."
        try:
            tail = self._tail_file(path, line_count=500)
        except FileNotFoundError as exc:
            if category == "in_progress":
                return tr("Waiting for stdout log.")
            return f"Could not read stdout log {path}: {exc}"
        except OSError as exc:
            return f"Could not read stdout log {path}: {exc}"
        header = f"{path}\n{'-' * min(len(str(path)), 80)}"
        body = tail if tail.strip() else tr("The log file is empty.")
        return f"{header}\n{body}"

    @staticmethod
    def _format_sequence(sequence: str) -> str:
        block_size = 10
        number_width = len(str(len(sequence)))
        lines = [
            f"{offset + 1:>{number_width}}  {sequence[offset : offset + block_size]}"
            for offset in range(0, len(sequence), block_size)
        ]
        return "\n".join(lines) or "—"

    def _output_data_path(self, meta: dict) -> Path | None:
        job_id = str(meta.get("job_id", ""))
        if not job_id:
            return None
        job_dir = self.store.job_dir_for(job_id).resolve()
        root = self.store.root.resolve()
        if job_dir.parent != root:
            return None
        raw_output = (meta.get("paths") or {}).get("output") or job_dir / "output"
        output_root = Path(raw_output)
        if not output_root.is_absolute():
            output_root = job_dir / output_root
        output_root = output_root.resolve()
        if not output_root.is_relative_to(job_dir) or not output_root.is_dir():
            return None
        prepared_input = (meta.get("paths") or {}).get("prepared_input")
        if prepared_input:
            path = Path(prepared_input).resolve()
            if path.is_relative_to(output_root) and path.is_file():
                return path
        data_paths = sorted(output_root.rglob("*_data.json"))
        return data_paths[-1] if data_paths else None

    @classmethod
    def _information_table(cls, output_data: dict, output_dir: Path | None = None) -> Table:
        seeds = output_data.get("modelSeeds") or output_data.get("model_seeds") or []
        if not seeds and output_dir is not None:
            seeds = sorted({
                match.group(1)
                for path in output_dir.glob("seed-*_sample-*")
                if (match := re.match(r"seed-(\d+)_sample-", path.name))
            })
        seed_text = ", ".join(str(seed) for seed in seeds) if seeds else "Unknown"
        table = Table(
            title=f"Model seed: {seed_text}",
            expand=True,
            show_lines=True,
        )
        table.add_column("Type", no_wrap=True)
        table.add_column("Copies", justify="right", no_wrap=True)
        table.add_column("Sequence")
        entries = output_data.get("sequences") or []
        for entry in entries:
            if not isinstance(entry, dict) or not entry:
                continue
            entity_type, entity = next(iter(entry.items()))
            if not isinstance(entity, dict):
                continue
            normalized_type = entity_type.lower()
            type_labels = {"proteinchain": "Protein", "ccd_code": "CCD Code"}
            type_label = type_labels.get(normalized_type, entity_type.title())
            ids = entity.get("id") or entity.get("ids") or []
            copies = len(ids) if isinstance(ids, (list, tuple)) else 1
            sequence = entity.get("sequence")
            is_sequence = sequence is not None
            if sequence is None:
                sequence = entity.get("ccdCodes") or entity.get("ccd_code") or entity.get("ion") or entity.get("smiles") or ""
            if isinstance(sequence, list):
                sequence = ", ".join(str(value) for value in sequence)
            table.add_row(
                type_label,
                str(copies or entity.get("count", 1)),
                cls._format_sequence(str(sequence)) if is_sequence else str(sequence) or "—",
            )
        if not entries:
            table.add_row("—", "—", "No sequence information in job output")
        return table

    def _render_result(
        self, meta: dict, category: str, prepared_input: Path | None = None, log_text: str = ""
    ) -> None:
        result = self.query_one("#result", Static)
        result.remove_class("success", "failed", "running")
        if category == "completed":
            output = (meta.get("paths") or {}).get("output") or "Unavailable"
            output_label = "Output"
            if prepared_input is not None:
                output = str(prepared_input)
                output_label = tr("Prepared AF3 input")
            elapsed = self._elapsed_seconds(meta, log_text)
            runtime = self._format_duration(elapsed) if elapsed is not None else "—"
            result.add_class("success")
            job_id = meta.get("dsub_job_id") or meta.get("job_id") or "?"
            result.update(
                f"[bold green]{job_id} JOB SUCCEEDED[/bold green] · "
                f"[bold]Runtime:[/bold] {runtime}\n"
                f"[bold]{output_label}:[/bold] {output}\n"
                f"[bold]Log:[/bold] {self._stdout_path(meta) or 'Unavailable'}"
            )
            return
        if category == "failed":
            details = "No failure details recorded."
            if not meta.get("dsub_job_id") and meta.get("submit_output"):
                lines = str(meta["submit_output"]).strip().splitlines()
                if lines:
                    details = lines[-1]
            result.add_class("failed")
            job_id = meta.get("dsub_job_id") or meta.get("job_id") or "?"
            result.update(
                f"[bold red]{job_id} JOB FAILED[/bold red] · "
                f"[bold]Details:[/bold] {details[:120]}"
            )
            return
        if category == "in_progress":
            state = str(meta.get("donau_state") or meta.get("status") or "unknown").upper()
            result.add_class("running")
            job_id = meta.get("dsub_job_id") or meta.get("job_id") or "?"
            dependency = meta.get("preparation_dsub_job_id")
            dependency_text = (
                "\n" + tr("Preparation job ID: {job_id}", job_id=dependency)
                if dependency else ""
            )
            phase_label = tr(PHASE_LABELS[self._display_category(meta)])
            result.update(
                f"[bold yellow]{job_id} {phase_label}[/bold yellow] · "
                f"[bold]Donau state:[/bold] {state}{dependency_text}"
            )
            return
        if category == "saved_draft":
            result.update("[bold]SAVED DRAFT[/bold] · This job has not been submitted yet.")
            return
        result.update("[bold]EXAMPLE JOB[/bold] · Clone and reuse to run this example.")

    @work(thread=True, name="history-status-sync", group="history-status")
    def _sync_donau_statuses(self, *, recover: bool = False) -> None:
        # Periodic polls may be skipped; a manual refresh waits for the current poll.
        if not self._status_sync_lock.acquire(blocking=recover):
            return
        try:
            if not get_current_worker().is_cancelled:
                self._query_and_sync_donau_statuses(recover=recover)
        finally:
            self._status_sync_lock.release()

    def _sync_status_from_donau(self, meta: dict, *, recovered: dict | None = None) -> dict:
        """Query Donau for one job and persist the latest status fields."""
        recovered = recovered or {}
        dsub_job_id = meta.get("dsub_job_id") or recovered.get("dsub_job_id")
        if not dsub_job_id:
            return {}
        info = self.submitter.query_job_info(str(dsub_job_id))
        state = info["state"]
        status = self.submitter.local_status(state)
        extra = {"donau_state": state}
        for field in ("name", "bh_log_dir"):
            if not meta.get(field) and recovered.get(field):
                extra[field] = recovered[field]
        for field, key in (
            ("start_time", "scheduler_start_time"),
            ("end_time", "scheduler_end_time"),
            ("wallclock_duration", "job_wallclock_duration"),
        ):
            if field == "wallclock_duration" and status == "in_progress":
                continue
            if info.get(field) is not None:
                extra[key] = info[field]
        updates = {"status": status, "dsub_job_id": str(dsub_job_id), **extra}
        if any(meta.get(key) != value for key, value in updates.items()):
            self.store.update_status(
                self.store.job_dir_for(str(meta["job_id"])),
                status,
                dsub_job_id=str(dsub_job_id),
                extra=extra,
                require_existing=True,
            )
        return updates

    def _query_and_sync_donau_statuses(self, *, recover: bool = False) -> None:
        changed = False
        errors = []
        active_statuses = {"submitted", "running", "queued", "waiting", "pending"}
        previous_jobs = {meta["job_id"]: meta for meta in self._history_snapshot}
        jobs = self._history_jobs()
        recoveries = {}
        if recover:
            recoveries = recover_bh_receipts(
                (self.store.job_dir_for(str(meta["job_id"])) for meta in jobs
                 if not (meta.get("bh_log_dir") or meta.get("spec"))
                 and meta.get("donau_state")
                 and str(meta.get("status", "")).lower() in active_statuses | {"completed", "failed"}),
                Path.home() / "jobs" / "lx-run",
            )
        for meta in jobs:
            previous = previous_jobs.get(meta["job_id"])
            if previous is not None and (
                previous.get("timing_summary") != meta.get("timing_summary")
                or (previous.get("phase") and previous != meta)
            ):
                changed = True
            recovered = recoveries.get(self.store.job_dir_for(str(meta["job_id"])))
            dsub_job_id = meta.get("dsub_job_id")
            if recovered and dsub_job_id and str(dsub_job_id) != recovered["dsub_job_id"]:
                recovered = None
            if not recovered and (
                not dsub_job_id or str(meta.get("status", "")).lower() not in active_statuses
            ):
                continue
            try:
                updates = self._sync_status_from_donau(meta, recovered=recovered)
                if any(meta.get(key) != value for key, value in updates.items()):
                    changed = True
            except Exception as exc:
                errors.append(f"{meta.get('job_id', '?')}: {exc}")
        self.app.call_from_thread(self._status_sync_finished, changed, errors, recover)

    def _status_sync_finished(self, changed: bool, errors: list[str], refresh_detail: bool = False) -> None:
        if changed:
            if refresh_detail:
                self._reload_history()
            else:
                self._load_history()
        if errors:
            message = f"Could not refresh {len(errors)} Donau job status(es): {errors[0]}"
            if message != self._last_status_error:
                self.notify(message, severity="warning")
            self._last_status_error = message
        else:
            self._last_status_error = None

    def action_previous_page(self) -> None:
        self._page = max(0, self._page - 1)
        self._render_history()

    def action_next_page(self) -> None:
        page_count = max(1, (len(self._filtered) + self._page_size - 1) // self._page_size)
        self._page = min(page_count - 1, self._page + 1)
        self._render_history()

    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        self._select_index(event.list_view.index)

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        self._select_index(event.list_view.index)

    def _select_index(self, index: int | None) -> None:
        if index is None or index >= len(self._metas):
            return
        meta = self._metas[index]
        self._selected_id = str(meta.get("job_id", ""))
        self._set_detail_refresh_enabled(meta)
        self._render_detail(meta)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_delete":
            self._confirm_delete_selected()
        elif event.button.id == "btn_stop_job":
            self._stop_selected_job()
        elif event.button.id == "btn_previous":
            self.action_previous_page()
        elif event.button.id == "btn_next":
            self.action_next_page()
        elif event.button.id == "btn_refresh":
            self.action_refresh()
        elif event.button.id == "btn_back":
            self.app.pop_screen()
        elif event.button.id == "btn_clone":
            self._clone()
        elif event.button.id == "btn_export":
            self._export()
        elif event.button.id == "btn_rename":
            self._rename()

    def _stop_selected_job(self) -> None:
        meta = self._selected_meta()
        if meta is None:
            self.notify("Select a job first", severity="warning")
            return
        if self._category(str(meta.get("status", ""))) != "in_progress":
            self.notify("Only active jobs can be stopped", severity="warning")
            return
        dsub_job_id = str(meta.get("dsub_job_id") or meta.get("preparation_dsub_job_id") or "")
        if not dsub_job_id:
            self.notify("This job has no Donau job ID", severity="warning")
            return
        button = self.query_one("#btn_stop_job", Button)
        button.disabled = True
        button.label = "Stopping…"
        self._run_stop_job(dsub_job_id, str(meta.get("job_id", "")))

    @work(thread=True, exclusive=True, name="history-stop-job")
    def _run_stop_job(self, dsub_job_id: str, local_job_id: str) -> None:
        try:
            message = self.submitter.stop_job(dsub_job_id)
        except Exception as exc:
            error = str(exc)
            message = ""
        else:
            error = ""
        self.app.call_from_thread(
            self._stop_job_finished, local_job_id, error, message
        )

    def _stop_job_finished(self, local_job_id: str, error: str, message: str) -> None:
        button = self.query_one("#btn_stop_job", Button)
        button.label = tr("Stop job")
        selected = self._selected_meta()
        if selected is not None:
            self._set_detail_refresh_enabled(selected)
        if error:
            self.notify(f"Stop failed: {error}", severity="error")
            return
        self.notify(message or f"Stop request sent for Donau job {local_job_id}.")
        self._sync_donau_statuses()

    def _selected_meta(self) -> dict | None:
        return next(
            (
                meta
                for meta in self._metas
                if str(meta.get("job_id", "")) == self._selected_id
            ),
            None,
        )

    def _confirm_delete_selected(self) -> None:
        meta = self._selected_meta()
        if meta is None:
            self.notify("Select a job", severity="warning")
            return
        if self._category(str(meta.get("status", ""))) == "examples":
            self.notify("Example jobs cannot be deleted", severity="warning")
            return
        job_label = str(meta.get("name") or meta.get("job_id") or "this job")
        self.app.push_screen(
            DeleteJobConfirmScreen(job_label), self._on_delete_confirmed
        )

    def _on_delete_confirmed(self, confirmed: bool) -> None:
        if not confirmed:
            return
        meta = self._selected_meta()
        if meta is None:
            self._reload_history()
            return
        job_id = str(meta.get("job_id", ""))
        job_label = str(meta.get("name") or job_id)
        try:
            self.store.delete_job(job_id)
        except Exception as exc:
            self.notify(tr("Remove failed: {error}", error=exc), severity="error")
            return
        if self._selected_id == job_id:
            self._selected_id = None
        self._reload_history()
        self.notify(tr("Removed {job_label} from history. Files were kept.", job_label=job_label))

    def _clone_spec(self, meta: dict) -> JobSpec:
        cloned = editable_job_spec(meta)
        if (
            self._category(str(meta.get("status", ""))) == "completed"
            and cloned.inferred_run_data_pipeline
        ):
            output_path = self._output_data_path(meta)
            if output_path is None and meta.get("preparation_dsub_job_id"):
                preparation_id = str(meta["preparation_dsub_job_id"])
                for candidate in self.store.list_jobs(include_hidden=True, summary_only=True):
                    if (
                        str(candidate.get("dsub_job_id")) == preparation_id
                        and (candidate.get("spec") or {}).get("run_inference") is False
                    ):
                        output_path = self._output_data_path(candidate)
                        break
            if output_path is not None:
                prepared = import_any_json(output_path)
                if not prepared.entities:
                    raise ValueError(f"No entities in prepared JSON: {output_path}")
                for entity in prepared.entities:
                    if entity.entity_type in (EntityType.PROTEIN, EntityType.RNA):
                        entity.prepared_search_query = (entity.entity_type, entity.sequence)
                cloned.entities = prepared.entities
                if not cloned.model_seeds:
                    cloned.model_seeds = prepared.model_seeds
        if not cloned.model_seeds:
            json_path = (meta.get("paths") or {}).get("json")
            if json_path:
                try:
                    with Path(json_path).open("r", encoding="utf-8") as stream:
                        input_data = json.load(stream)
                    seeds = input_data.get("modelSeeds")
                    if isinstance(seeds, list) and all(
                        isinstance(seed, int) and not isinstance(seed, bool) for seed in seeds
                    ):
                        cloned.model_seeds = seeds
                except (OSError, json.JSONDecodeError):
                    pass
        return cloned

    def _clone(self) -> None:
        from af3_tui.screens.compose import ComposeScreen

        meta = self._selected_meta()
        if meta is None:
            self.notify("Select a job", severity="warning")
            return
        compose = next(
            (
                screen
                for screen in reversed(self.app.screen_stack)
                if isinstance(screen, ComposeScreen)
            ),
            None,
        )
        if compose is None:
            self.notify("Compose screen is not open", severity="warning")
            return
        self.query_one("#btn_clone", Button).disabled = True
        self._load_clone(meta, compose)

    @work(thread=True, group="history-clone", exclusive=True)
    def _load_clone(self, meta: dict, compose: Screen) -> None:
        worker = get_current_worker()
        try:
            if self._category(str(meta.get("status", ""))) != "examples":
                job_dir = self.store.job_dir_for(str(meta["job_id"]))
                meta = self.store.read_meta(job_dir)
            cloned = self._clone_spec(meta)
        except (OSError, ValueError, TypeError, KeyError) as exc:
            cloned = None
            error = str(exc)
        else:
            error = ""

        def finish() -> None:
            if worker.is_cancelled:
                return
            self.query_one("#btn_clone", Button).disabled = False
            if self.app.screen is not self:
                return
            if cloned is None:
                self.notify(f"Could not prepare job: {error}", severity="error")
                return
            compose.load_spec(cloned)
            self.notify(f"Cloned {cloned.name} into Compose")
            while self.app.screen is not compose:
                self.app.pop_screen()

        if not worker.is_cancelled:
            self.app.call_from_thread(finish)

    def _export(self) -> None:
        meta = self._selected_meta()
        if meta is None:
            self.notify("Select a job", severity="warning")
            return
        if not self._can_export(meta):
            self.notify(tr("Output directory does not exist"), severity="warning")
            return
        if self._exporting:
            return
        self._exporting = True
        self._set_detail_refresh_enabled(meta)
        self._run_export(str(meta.get("job_id") or ""))

    @work(thread=True, group="history-export")
    def _run_export(self, job_id: str) -> None:
        try:
            job_dir = self.store.job_dir_for(job_id).resolve()
            if job_dir.parent != self.store.root.resolve():
                raise ValueError("Job path is outside the job store")
            archive_path = export_job_archive(job_dir, self.store.read_meta(job_dir))
        except Exception as exc:
            if not get_current_worker().is_cancelled:
                self.app.call_from_thread(self._export_finished, None, str(exc))
            return
        if not get_current_worker().is_cancelled:
            self.app.call_from_thread(self._export_finished, archive_path)

    def _export_finished(self, archive_path: Path | None, error: str = "") -> None:
        self._exporting = False
        meta = self._selected_meta()
        if meta is not None:
            self._set_detail_refresh_enabled(meta)
        if archive_path is None:
            self.notify(f"Export failed: {error}", severity="error")
            return
        try:
            self.app.copy_to_clipboard(str(archive_path))
        except Exception:
            pass
        self.notify(tr("Exported ZIP: {path}", path=archive_path))

    def _rename(self) -> None:
        meta = self._selected_meta()
        if meta is None:
            self.notify("Select a job", severity="warning")
            return
        if self._category(str(meta.get("status", ""))) == "examples":
            self.notify("Example jobs cannot be renamed", severity="warning")
            return
        job_id = str(meta.get("job_id") or "")
        current = str(meta.get("name") or job_id)

        def apply(new_name) -> None:
            if not new_name:
                return
            try:
                self.store.rename_job(job_id, str(new_name))
            except Exception as exc:
                self.notify(f"Rename failed: {exc}", severity="error")
                return
            self._reload_history()
            self.notify(f"Renamed to {new_name}")

        self.app.push_screen(RenameJobScreen(current), apply)
