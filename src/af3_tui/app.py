"""Textual application entrypoint."""

from __future__ import annotations

from textual.app import App

from af3_tui.screens.compose import ComposeScreen
from af3_tui.state import new_job_spec


class Af3TuiApp(App[None]):
    TITLE = "AlphaFold3 TUI for Donau"
    ENABLE_COMMAND_PALETTE = False
    CSS = """
    Screen { background: $surface; }
    """

    def __init__(self) -> None:
        super().__init__()
        self.job = new_job_spec()

    def on_mount(self) -> None:
        self.push_screen(ComposeScreen(self.job))


def main() -> None:
    Af3TuiApp().run()


if __name__ == "__main__":
    main()
