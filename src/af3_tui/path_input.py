"""Textual input with inline filesystem path completion."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from textual import events
from textual.suggester import Suggester
from textual.widgets import Input


def normalize_path(value: str) -> str:
    """Expand home and environment references as paths, without invoking a shell."""
    return os.path.expanduser(os.path.expandvars(value))


def _path_suggestion(raw_path: str) -> str:
    if not raw_path:
        return ""
    if raw_path == "~":
        return "~/"

    path = Path(normalize_path(raw_path))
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
        return ""

    matching = [entry for entry in entries if entry.name.startswith(fragment)]
    exact = next(
        (entry for entry in matching if entry.name == fragment),
        None,
    )
    if exact is not None:
        return raw_path + os.sep if exact.is_dir() and not raw_path.endswith(os.sep) else raw_path
    if not matching:
        return ""

    completion = matching[0]
    suffix = completion.name[len(fragment) :]
    if completion.is_dir():
        suffix += os.sep
    return raw_path + suffix


class FilesystemPathSuggester(Suggester):
    """Suggest existing filesystem paths for Textual's gray inline completion."""

    def __init__(self) -> None:
        super().__init__(case_sensitive=True)

    async def get_suggestion(self, value: str) -> str | None:
        suggestion = _path_suggestion(value)
        return suggestion or None


class PathAutocompleteInput(Input):
    """Show a filesystem completion and accept it with Tab or Right."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        kwargs.setdefault("suggester", FilesystemPathSuggester())
        super().__init__(*args, **kwargs)

    def on_blur(self) -> None:
        self.value = normalize_path(self.value)

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input is self:
            self.value = normalize_path(self.value)
            event.value = self.value

    def on_mount(self) -> None:
        self._update_suggestion()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input is self:
            self._update_suggestion()

    def on_key(self, event: events.Key) -> None:
        if event.key in ("enter", "tab", "right") and self.cursor_at_end:
            expanded = normalize_path(self.value)
            if expanded != self.value:
                self.value = expanded
                self.cursor_position = len(expanded)
                self._update_suggestion()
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
        self._suggestion = _path_suggestion(self.value)
