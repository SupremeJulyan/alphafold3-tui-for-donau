"""Textual application entrypoint."""

from __future__ import annotations

from textual.app import App

from af3_tui.backend.config import load_user_settings, migrate_user_settings
from af3_tui.backend.store import JobStore
from af3_tui.screens.compose import ComposeScreen
from af3_tui.state import new_job_spec


class Af3TuiApp(App[None]):
    TITLE = "af3-tui for Donau"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: $surface; }
    Input, TextArea, Checkbox, Switch, DataTable, ListView, ListItem, SelectionList {
        border: round $primary;
    }
    Select {
        border: none;
        padding: 0;
        height: 3;
    }
    SelectCurrent, SelectOverlay {
        border: round $primary;
    }
    Button {
        border: round $primary;
    }
    #entity_list, #editor, #more_menu, #dialog, #history_filter_dialog, #rename_job_dialog {
        border: round $primary;
    }
    """

    def __init__(self) -> None:
        migrate_user_settings()
        super().__init__()
        self.job = JobStore().load_current_draft() or new_job_spec()
        saved_queue = (load_user_settings().get("dsub") or {}).get("queue")
        if saved_queue:
            self.job.dsub.queue = saved_queue

    def on_mount(self) -> None:
        self.push_screen(ComposeScreen(self.job))


def main() -> None:
    Af3TuiApp().run()


if __name__ == "__main__":
    main()
