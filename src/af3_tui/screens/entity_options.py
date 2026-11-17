"""Entity-scoped editors opened from the Compose screen's More menu."""

from __future__ import annotations

from pathlib import Path
from typing import List, Optional

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Checkbox,
    Input,
    Label,
    ListItem,
    ListView,
    Static,
    TextArea,
)

from af3_tui.backend.models import EntitySpec, NucleicAcidModification, ProteinModification, TemplateSpec
from af3_tui.path_input import PathAutocompleteInput


_EDITOR_CSS = """
ModalScreen { align: center middle; }
#dialog {
    width: 90%;
    max-width: 100;
    height: auto;
    max-height: 90%;
    border: round $primary;
    background: $surface;
    padding: 1 2;
}
#dialog_title { text-style: bold; height: auto; margin-bottom: 1; }
#dialog_help { color: $text-muted; height: auto; margin-bottom: 1; }
.dialog_row { height: auto; margin-bottom: 1; }
#ptm_code, #ptm_position, #na_mod_code, #na_mod_position { width: 1fr; }
#ptm_list, #na_mod_list, #template_list { height: 7; border: round $primary; margin-bottom: 1; }
#msa_dialog { height: 90%; }
#msa_scroll { height: 1fr; }
#unpaired_msa, #paired_msa { height: 10; margin-bottom: 1; }
#template_path { width: 1fr; }
#query_indices, #template_indices { width: 1fr; }
.dialog_actions { height: auto; align-horizontal: right; }
.dialog_actions Button { margin-left: 1; }
"""


class PtmEditorScreen(ModalScreen):
    """Edit protein post-translational modifications for one entity."""

    CSS = _EDITOR_CSS

    def __init__(self, entity: EntitySpec) -> None:
        super().__init__()
        self.entity = entity
        self.modifications = list(entity.modifications)
        self._selected: Optional[int] = None

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog"):
            yield Static(f"PTMs · {self.entity.label()}", id="dialog_title")
            yield Static(
                "Enter a CCD component code and 1-based residue position (for example SEP, 12).",
                id="dialog_help",
            )
            with Horizontal(classes="dialog_row"):
                yield Input(placeholder="PTM CCD code, e.g. SEP", id="ptm_code")
                yield Input(placeholder="Position", type="integer", id="ptm_position")
                yield Button("Add", id="add_ptm", variant="primary")
            yield ListView(id="ptm_list")
            with Horizontal(classes="dialog_actions"):
                yield Button("Remove selected", id="remove_ptm")
                yield Button("Cancel", id="cancel_ptm")
                yield Button("Save", id="save_ptm", variant="success")

    def on_mount(self) -> None:
        self._refresh_list()
        self.query_one("#remove_ptm", Button).disabled = True

    def _refresh_list(self) -> None:
        view = self.query_one("#ptm_list", ListView)
        view.clear()
        for modification in self.modifications:
            view.append(
                ListItem(
                    Label(
                        f"{modification.ptm_type} at residue {modification.ptm_position}"
                    )
                )
            )
        if self._selected is not None and self._selected >= len(self.modifications):
            self._selected = None
        self.query_one("#remove_ptm", Button).disabled = self._selected is None

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id != "ptm_list":
            return
        self._selected = event.list_view.index
        self.query_one("#remove_ptm", Button).disabled = self._selected is None

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "add_ptm":
            ptm_type = self.query_one("#ptm_code", Input).value.strip().upper()
            raw_position = self.query_one("#ptm_position", Input).value.strip()
            try:
                position = int(raw_position)
            except ValueError:
                self.notify("Enter a 1-based residue position", severity="warning")
                return
            if not ptm_type:
                self.notify("Enter a PTM CCD code", severity="warning")
                return
            if position < 1 or position > len(self.entity.sequence):
                self.notify(
                    f"PTM position must be between 1 and {len(self.entity.sequence)}",
                    severity="warning",
                )
                return
            self.modifications.append(
                ProteinModification(ptm_type=ptm_type, ptm_position=position)
            )
            self._selected = None
            self.query_one("#ptm_code", Input).value = ""
            self.query_one("#ptm_position", Input).value = ""
            self._refresh_list()
        elif button_id == "remove_ptm":
            if self._selected is not None:
                del self.modifications[self._selected]
                self._selected = None
                self._refresh_list()
        elif button_id == "save_ptm":
            self.entity.modifications = list(self.modifications)
            self.dismiss(True)
        elif button_id == "cancel_ptm":
            self.dismiss(False)


class NucleicAcidModificationEditorScreen(ModalScreen):
    """Edit base modifications for one DNA or RNA entity."""

    CSS = _EDITOR_CSS

    def __init__(self, entity: EntitySpec) -> None:
        super().__init__()
        self.entity = entity
        self.modifications = list(entity.modifications)
        self._selected: Optional[int] = None

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog"):
            yield Static(f"Modifications · {self.entity.label()}", id="dialog_title")
            yield Static(
                "Enter a CCD component code and 1-based base position (for example 5MC, 12).",
                id="dialog_help",
            )
            with Horizontal(classes="dialog_row"):
                yield Input(placeholder="Modification CCD code", id="na_mod_code")
                yield Input(placeholder="Base position", type="integer", id="na_mod_position")
                yield Button("Add", id="add_na_mod", variant="primary")
            yield ListView(id="na_mod_list")
            with Horizontal(classes="dialog_actions"):
                yield Button("Remove selected", id="remove_na_mod")
                yield Button("Cancel", id="cancel_na_mod")
                yield Button("Save", id="save_na_mod", variant="success")

    def on_mount(self) -> None:
        self._refresh_list()
        self.query_one("#remove_na_mod", Button).disabled = True

    def _refresh_list(self) -> None:
        view = self.query_one("#na_mod_list", ListView)
        view.clear()
        for modification in self.modifications:
            view.append(
                ListItem(
                    Label(
                        f"{modification.modification_type} at base {modification.base_position}"
                    )
                )
            )
        if self._selected is not None and self._selected >= len(self.modifications):
            self._selected = None
        self.query_one("#remove_na_mod", Button).disabled = self._selected is None

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id != "na_mod_list":
            return
        self._selected = event.list_view.index
        self.query_one("#remove_na_mod", Button).disabled = self._selected is None

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "add_na_mod":
            modification_type = self.query_one("#na_mod_code", Input).value.strip().upper()
            raw_position = self.query_one("#na_mod_position", Input).value.strip()
            try:
                position = int(raw_position)
            except ValueError:
                self.notify("Enter a 1-based base position", severity="warning")
                return
            if not modification_type:
                self.notify("Enter a modification CCD code", severity="warning")
                return
            if position < 1 or position > len(self.entity.sequence):
                self.notify(
                    f"Base position must be between 1 and {len(self.entity.sequence)}",
                    severity="warning",
                )
                return
            self.modifications.append(
                NucleicAcidModification(
                    modification_type=modification_type, base_position=position
                )
            )
            self._selected = None
            self.query_one("#na_mod_code", Input).value = ""
            self.query_one("#na_mod_position", Input).value = ""
            self._refresh_list()
        elif button_id == "remove_na_mod":
            if self._selected is not None:
                del self.modifications[self._selected]
                self._selected = None
                self._refresh_list()
        elif button_id == "save_na_mod":
            self.entity.modifications = list(self.modifications)
            self.dismiss(True)
        elif button_id == "cancel_na_mod":
            self.dismiss(False)


class CustomMsaEditorScreen(ModalScreen):
    """Edit custom paired and unpaired A3M content for one entity."""

    CSS = _EDITOR_CSS

    def __init__(self, entity: EntitySpec) -> None:
        super().__init__()
        self.entity = entity

    def compose(self) -> ComposeResult:
        with Vertical(id="dialog", classes="msa_dialog"):
            yield Static(f"Custom MSA · {self.entity.label()}", id="dialog_title")
            yield Static(
                "Paste A3M content. When either field is supplied, the data pipeline is disabled. "
                "Leave both blank to use database search, or enable the empty-MSA option to run without MSA.",
                id="dialog_help",
            )
            with VerticalScroll(id="msa_scroll"):
                yield Label("Unpaired MSA")
                yield TextArea(self.entity.unpaired_msa or "", id="unpaired_msa")
                yield Label("Paired MSA")
                yield TextArea(self.entity.paired_msa or "", id="paired_msa")
            yield Checkbox(
                "Keep empty MSA fields (run without MSA database search)",
                value=(self.entity.unpaired_msa is not None or self.entity.paired_msa is not None),
                id="keep_empty_msa",
            )
            with Horizontal(classes="dialog_actions"):
                yield Button("Cancel", id="cancel_msa")
                yield Button("Save", id="save_msa", variant="success")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "cancel_msa":
            self.dismiss(False)
        elif event.button.id == "save_msa":
            unpaired = self.query_one("#unpaired_msa", TextArea).text
            paired = self.query_one("#paired_msa", TextArea).text
            keep_empty = self.query_one("#keep_empty_msa", Checkbox).value
            if unpaired or paired or keep_empty:
                self.entity.unpaired_msa = unpaired
                self.entity.paired_msa = paired
            else:
                self.entity.unpaired_msa = None
                self.entity.paired_msa = None
            self.dismiss(True)


class TemplateSettingsScreen(ModalScreen):
    """Configure automatic template search or custom templates for one protein."""

    CSS = _EDITOR_CSS

    def __init__(self, entity: EntitySpec) -> None:
        super().__init__()
        self.entity = entity
        self.templates = list(entity.templates or [])
        self._selected: Optional[int] = None

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog"):
            yield Static(f"Template settings · {self.entity.label()}", id="dialog_title")
            yield Static(
                "Choose automatic search, or provide custom single-chain mmCIF templates. "
                "Index lists are comma-separated and 0-based.",
                id="dialog_help",
            )
            yield Checkbox(
                "Use automatic template search (data pipeline)",
                value=self.entity.templates is None,
                id="auto_templates",
            )
            yield Button("Upload template mmCIF path", id="btn_upload_template")
            with Vertical(id="template_path_form"):
                yield Label("Template mmCIF file path")
                yield PathAutocompleteInput(
                    placeholder="/path/to/template.cif", id="template_path"
                )
                with Horizontal(classes="dialog_row"):
                    yield Input(placeholder="Query indices: 0,1,2", id="query_indices")
                    yield Input(placeholder="Template indices: 0,1,2", id="template_indices")
                with Horizontal(classes="dialog_row"):
                    yield Button("Add template", id="add_template", variant="primary")
                    yield Button("Cancel", id="cancel_template_upload")
            yield ListView(id="template_list")
            with Horizontal(classes="dialog_row"):
                yield Button("Remove selected", id="remove_template")
            with Horizontal(classes="dialog_actions"):
                yield Button("Cancel", id="cancel_templates")
                yield Button("Save", id="save_templates", variant="success")

    def on_mount(self) -> None:
        self.query_one("#template_path_form").display = False
        self._refresh_list()
        self.query_one("#remove_template", Button).disabled = True
        self.query_one("#btn_upload_template", Button).disabled = self.query_one(
            "#auto_templates", Checkbox
        ).value

    def _refresh_list(self) -> None:
        view = self.query_one("#template_list", ListView)
        view.clear()
        for template in self.templates:
            source = (
                Path(template.mmcif_path).name
                if template.mmcif_path
                else "Inline mmCIF"
            )
            view.append(
                ListItem(
                    Label(
                        f"{source} · {len(template.query_indices)} residue mappings"
                    )
                )
            )
        if self._selected is not None and self._selected >= len(self.templates):
            self._selected = None
        self.query_one("#remove_template", Button).disabled = self._selected is None

    def on_checkbox_changed(self, event: Checkbox.Changed) -> None:
        if event.checkbox.id == "auto_templates":
            self.query_one("#btn_upload_template", Button).disabled = event.value

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        if event.list_view.id != "template_list":
            return
        self._selected = event.list_view.index
        self.query_one("#remove_template", Button).disabled = self._selected is None

    @staticmethod
    def _parse_indices(raw: str) -> List[int]:
        values = [part.strip() for part in raw.split(",") if part.strip()]
        if not values:
            raise ValueError("Enter at least one residue index")
        try:
            indices = [int(value) for value in values]
        except ValueError as exc:
            raise ValueError("Indices must be comma-separated integers") from exc
        if any(index < 0 for index in indices):
            raise ValueError("Indices must be 0-based non-negative integers")
        return indices

    def _add_template(self) -> None:
        path_input = self.query_one("#template_path", Input).value.strip()
        if not path_input:
            self.notify("Enter a template mmCIF path", severity="warning")
            return
        try:
            path = Path(path_input).expanduser().resolve(strict=True)
        except OSError as exc:
            self.notify(f"Template file is unavailable: {exc}", severity="error")
            return
        if not path.is_file():
            self.notify("Template path must point to a file", severity="warning")
            return
        try:
            query_indices = self._parse_indices(
                self.query_one("#query_indices", Input).value
            )
            template_indices = self._parse_indices(
                self.query_one("#template_indices", Input).value
            )
        except ValueError as exc:
            self.notify(str(exc), severity="warning")
            return
        if len(query_indices) != len(template_indices):
            self.notify(
                "Query and template index lists must have equal lengths",
                severity="warning",
            )
            return
        if any(index >= len(self.entity.sequence) for index in query_indices):
            self.notify("Query indices must be within the protein sequence", severity="warning")
            return
        self.templates.append(
            TemplateSpec(
                mmcif_path=str(path),
                query_indices=query_indices,
                template_indices=template_indices,
            )
        )
        self._selected = None
        self._refresh_list()
        self.query_one("#template_path", Input).value = ""
        self.query_one("#query_indices", Input).value = ""
        self.query_one("#template_indices", Input).value = ""
        self.query_one("#template_path_form").display = False
        self.query_one("#btn_upload_template", Button).focus()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "btn_upload_template":
            self.query_one("#template_path_form").display = True
            self.query_one("#template_path", Input).focus()
        elif button_id == "cancel_template_upload":
            self.query_one("#template_path", Input).value = ""
            self.query_one("#query_indices", Input).value = ""
            self.query_one("#template_indices", Input).value = ""
            self.query_one("#template_path_form").display = False
            self.query_one("#btn_upload_template", Button).focus()
        elif button_id == "add_template":
            self._add_template()
        elif button_id == "remove_template":
            if self._selected is not None:
                del self.templates[self._selected]
                self._selected = None
                self._refresh_list()
        elif button_id == "cancel_templates":
            self.dismiss(False)
        elif button_id == "save_templates":
            self.entity.templates = (
                None
                if self.query_one("#auto_templates", Checkbox).value
                else list(self.templates)
            )
            self.dismiss(True)
