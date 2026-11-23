"""Textual application entrypoint."""

from __future__ import annotations

from textual.app import App

from af3_tui.backend.config import sync_system_config_once
from af3_tui.backend.store import JobStore
from af3_tui.screens.compose import ComposeScreen
from af3_tui.state import new_job_spec


class Af3TuiApp(App[None]):
    TITLE = "AlphaFold3 TUI for Donau"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: $surface; }
    Input, TextArea, Select, Checkbox, Switch, DataTable, ListView, ListItem, SelectionList {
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
        sync_system_config_once()
        super().__init__()
        self.job = JobStore().load_current_draft() or new_job_spec()

    def on_mount(self) -> None:
        self.push_screen(ComposeScreen(self.job))


def main() -> None:
    Af3TuiApp().run()


if __name__ == "__main__":
    main()
