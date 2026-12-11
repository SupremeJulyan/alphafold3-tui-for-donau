"""Textual application entrypoint."""

from __future__ import annotations

from textual.app import App

from af3_tui.backend.config import migrate_user_settings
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
        defaults = new_job_spec()
        self.job = JobStore().load_current_draft() or defaults
        self.job.dsub.queue = defaults.dsub.queue

    def on_mount(self) -> None:
        self.push_screen(ComposeScreen(self.job))


def main() -> None:
    Af3TuiApp().run()


if __name__ == "__main__":
    main()
