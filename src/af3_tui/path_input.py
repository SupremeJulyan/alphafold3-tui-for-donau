"""Textual input with inline filesystem path completion."""

from __future__ import annotations

import os
from pathlib import Path

from textual import events
from textual.widgets import Input


class PathAutocompleteInput(Input):
    """Show a faded filesystem completion and accept it with Tab or Right."""

    def on_mount(self) -> None:
        self._update_suggestion()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input is self:
            self._update_suggestion()

    def on_key(self, event: events.Key) -> None:
        if event.key not in ("tab", "right") or not self.cursor_at_end:
            return
        suggestion = self._suggestion
        if not suggestion.startswith(self.value) or len(suggestion) <= len(self.value):
            return
        self.value = suggestion
        self.cursor_position = len(suggestion)
        self._suggestion = suggestion
        event.stop()
        event.prevent_default()

    def _update_suggestion(self) -> None:
        raw_path = self.value
        if not raw_path:
            self._suggestion = ""
            return
        if raw_path == "~":
            self._suggestion = "~/"
            return

        path = Path(raw_path).expanduser()
        if raw_path.endswith(os.sep):
            directory = path
            fragment = ""
        else:
            directory = path.parent
            fragment = path.name
            if directory == Path("."):
                directory = Path.cwd()

        try:
            entries = sorted(directory.iterdir(), key=lambda entry: entry.name.casefold())
        except OSError:
            self._suggestion = ""
            return

        matching = [
            entry
            for entry in entries
            if entry.name.casefold().startswith(fragment.casefold())
        ]
        exact = next(
            (entry for entry in matching if entry.name.casefold() == fragment.casefold()),
            None,
        )
        if exact is not None:
            self._suggestion = (
                raw_path + os.sep if exact.is_dir() and not raw_path.endswith(os.sep) else raw_path
            )
            return
        if not matching:
            self._suggestion = ""
            return

        completion = matching[0]
        suffix = completion.name[len(fragment) :]
        if completion.is_dir():
            suffix += os.sep
        self._suggestion = raw_path + suffix
