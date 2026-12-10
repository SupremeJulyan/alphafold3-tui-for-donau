"""Entity-scoped editors opened from the Compose screen's More menu."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import List, Optional

from textual.app import ComposeResult
from textual.containers import Horizontal, HorizontalScroll, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import (
    Button,
    Input,
    Label,
    ListItem,
    ListView,
    RadioButton,
    RadioSet,
    Select,
    Static,
    Checkbox,
    TextArea,
)

from af3_tui.backend.chemistry import read_input_text
from af3_tui.backend.models import (
    EntitySpec,
    EntityType,
    NucleicAcidModification,
    ProteinModification,
    TemplateSpec,
)
from af3_tui.backend.modifications import (
    ModificationChoice,
    dna_choices,
    glycan_roots,
    nucleic_modification_label,
    protein_choices,
    protein_modification_label,
    rna_choices,
)
from af3_tui.path_input import PathAutocompleteInput
from af3_tui.i18n import tr


_EDITOR_CSS = """
ModalScreen { align: center middle; }
#dialog {
    width: 90%;
    max-width: 100;
    height: auto;
    max-height: 90%;
    border: solid $primary;
    background: $surface;
    padding: 1 2;
}
#dialog_title { text-style: bold; height: auto; margin-bottom: 1; }
#dialog_help { color: $text-muted; height: auto; margin-bottom: 1; }
#learn_more { color: $text-muted; height: auto; margin-bottom: 1; }
.dialog_row { height: auto; margin-bottom: 1; }
#ptm_target, #na_mod_target { width: auto; min-width: 10; padding: 0 1; }
#ptm_choice, #ptm_glycan_root, #na_mod_choice { width: 2fr; }
#residue_strip { height: 2; margin-bottom: 1; }
#residue_strip Button.residue {
    border: none;
    min-width: 3;
    width: 3;
    height: 1;
    margin: 0 1 0 0;
    padding: 0;
}
#residue_strip Button.residue.modified { text-style: bold; }
#residue_strip Button.residue.selected { background: $primary; color: $text; }
#modification_controls { align-vertical: middle; }
#residue_pager { height: auto; margin-bottom: 1; }
#residue_pager Static { width: 1fr; padding: 1 0; }
#ptm_glycan_row { height: auto; margin-bottom: 1; }
#ptm_list, #na_mod_list, #template_list, #applied_mods { height: 6; border: solid $primary; margin-bottom: 1; }
#msa_dialog { height: 90%; }
.msa_mode { height: auto; margin-bottom: 1; }
#msa_uploads { height: auto; margin-bottom: 1; }
#msa_paired_path, #msa_unpaired_path, #template_path { width: 1fr; }
#query_indices, #template_indices { width: 1fr; }
#msa_status, #template_status { height: auto; color: $text-muted; }
#custom_mod_code { width: 1fr; }
#custom_mod_apply { width: auto; }
#template_mmcif_text, #msa_unpaired_text, #msa_paired_text { height: 8; }
#template_date_row { height: auto; margin-bottom: 1; }
#template_date { width: 1fr; }
#template_upload_panel { height: auto; }
.dialog_actions { height: auto; align-horizontal: right; }
.dialog_actions Button { margin-left: 1; }
"""


def _press_radio(radio_set: RadioSet, index: int) -> None:
    """Select a radio option programmatically (``pressed_index`` is read-only)."""
    buttons = list(radio_set.query(RadioButton))
    if 0 <= index < len(buttons):
        buttons[index].value = True


class _ModificationEditorBase(ModalScreen):
    """Shared residue-strip editor used by PTMs and base modifications."""

    CSS = _EDITOR_CSS
    PAGE_SIZE = 60

    def __init__(self, entity: EntitySpec) -> None:
        super().__init__()
        self.entity = entity
        self.modifications = list(entity.modifications)
        self._position: Optional[int] = None
        self._page = 0
        self._choices: List[ModificationChoice] = []

    # ---- subclass hooks -------------------------------------------------
    def _is_protein(self) -> bool:  # pragma: no cover - overridden
        raise NotImplementedError

    def _dialog_title(self) -> str:
        raise NotImplementedError

    def _warning(self) -> str:
        raise NotImplementedError

    def _label_for(self, modification) -> str:
        raise NotImplementedError

    def _choices_for(self, residue: str) -> List[ModificationChoice]:
        raise NotImplementedError

    def _make_modification(self, code: str, position: int):
        raise NotImplementedError

    def _modification_position(self, modification) -> int:
        raise NotImplementedError

    # ---- shared widget ids ---------------------------------------------
    def _position_input_id(self) -> str:
        return "ptm_position" if self._is_protein() else "na_mod_position"

    def _choice_select_id(self) -> str:
        return "ptm_choice" if self._is_protein() else "na_mod_choice"

    def _target_id(self) -> str:
        return "ptm_target" if self._is_protein() else "na_mod_target"

    def _glycan_row_id(self) -> str:
        return "ptm_glycan_row"

    def _delete_id(self) -> str:
        return "delete_ptm" if self._is_protein() else "delete_na_mod"

    def _applied_id(self) -> str:
        return "ptm_list" if self._is_protein() else "na_mod_list"

    # ---- composition ----------------------------------------------------
    def compose(self) -> ComposeResult:
        glycan_options = [(root.name, root.code) for root in glycan_roots()]
        with VerticalScroll(id="dialog"):
            yield Static(tr(self._dialog_title()), id="dialog_title")
            yield Static(tr(self._warning()), id="dialog_help")
            yield HorizontalScroll(id="residue_strip")
            with Horizontal(id="residue_pager"):
                yield Button("‹", id="residue_prev")
                yield Static("", id="residue_range")
                yield Button("›", id="residue_next")
            with Horizontal(id="modification_controls", classes="dialog_row"):
                yield Static(tr("Select a residue"), id=self._target_id())
                yield Select([], prompt=tr("None"), id=self._choice_select_id())
                yield Button(tr("Remove modification"), id=self._delete_id())
            with Horizontal(classes="dialog_row", id=self._glycan_row_id()):
                yield Select(glycan_options, prompt=tr("None"), id="ptm_glycan_root")
            with Horizontal(classes="dialog_row"):
                yield Input(placeholder=tr("Custom modification CCD ID"), id="custom_mod_code")
                yield Button(tr("Apply to selected residue"), id="custom_mod_apply")
            yield ListView(id=self._applied_id())
            with Horizontal(classes="dialog_actions"):
                yield Button(tr("Discard"), id="cancel_mods")
                yield Button(tr("Close"), id="close_mods")
                yield Button(tr("Save changes"), id="save_mods")

    async def on_mount(self) -> None:
        self.query_one(f"#{self._glycan_row_id()}").display = False
        self.query_one(f"#{self._delete_id()}", Button).disabled = True
        self.query_one(f"#{self._choice_select_id()}", Select).disabled = True
        self.query_one("#save_mods", Button).disabled = True
        await self._render_strip()
        self._render_applied()

    def load_entity(self, entity: EntitySpec) -> None:
        """Rebind this cached editor to ``entity`` before it is shown again."""
        self.entity = entity
        self.modifications = list(entity.modifications)
        self._position = None
        self._page = 0
        self._choices = []
        self.query_one("#custom_mod_code", Input).value = ""
        self.query_one("#ptm_glycan_root", Select).clear()
        self.query_one("#dialog_title", Static).update(tr(self._dialog_title()))
        self.query_one("#dialog_help", Static).update(tr(self._warning()))
        self.query_one(f"#{self._target_id()}", Static).update(tr("Select a residue"))
        self.query_one(f"#{self._delete_id()}", Button).label = tr("Remove modification")
        self.query_one("#cancel_mods", Button).label = tr("Discard")
        self.query_one("#close_mods", Button).label = tr("Close")
        self.query_one("#save_mods", Button).label = tr("Save changes")
        select = self.query_one(f"#{self._choice_select_id()}", Select)
        select.prompt = tr("None")
        select.set_options([])
        select.disabled = True
        self.query_one(f"#{self._glycan_row_id()}").display = False
        self.query_one(f"#{self._delete_id()}", Button).disabled = True
        self.query_one("#save_mods", Button).disabled = True
        self.call_later(self._render_strip)
        self._render_applied()

    def action_save_changes(self) -> None:
        self.entity.modifications = list(self.modifications)
        self.dismiss(True)

    # ---- rendering ------------------------------------------------------
    def _total(self) -> int:
        return len(self.entity.sequence)

    def _page_count(self) -> int:
        total = self._total()
        if total <= self.PAGE_SIZE:
            return 1
        return (total + self.PAGE_SIZE - 1) // self.PAGE_SIZE

    async def _render_strip(self) -> None:
        strip = self.query_one("#residue_strip", HorizontalScroll)
        await strip.remove_children()
        total = self._total()
        pager = self.query_one("#residue_pager")
        pager.display = self._page_count() > 1
        start = self._page * self.PAGE_SIZE
        end = min(total, start + self.PAGE_SIZE)
        buttons = []
        for offset in range(start, end):
            position = offset + 1
            residue = self.entity.sequence[offset].upper()
            button = Button(residue, id=f"residue-{position}", classes="residue")
            button.disabled = False
            button.set_class(position == self._position, "selected")
            if any(
                self._modification_position(item) == position
                for item in self.modifications
            ):
                button.add_class("modified")
            buttons.append(button)
        if buttons:
            await strip.mount_all(buttons)
        self.query_one("#residue_range", Static).update(
            f"{start + 1}–{end} of {total}" if total else "0 of 0"
        )
        self.query_one("#residue_prev", Button).disabled = self._page <= 0
        self.query_one("#residue_next", Button).disabled = (
            self._page >= self._page_count() - 1
        )

    def _render_applied(self) -> None:
        view = self.query_one(f"#{self._applied_id()}", ListView)
        view.clear()
        for item in self.modifications:
            view.append(ListItem(Label(self._label_for(item))))
        has_any = bool(self.modifications)
        view.display = has_any
        self.query_one("#save_mods", Button).disabled = False

    # ---- interaction ----------------------------------------------------
    async def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id or ""
        if button_id.startswith("residue-"):
            self._select_position(int(button_id.split("-", 1)[1]))
        elif button_id == "custom_mod_apply":
            code = self.query_one("#custom_mod_code", Input).value.strip()
            if self._position is None or not code or code.startswith("CCD_") or any(char.isspace() for char in code):
                self.notify(tr("Select a residue and enter a CCD ID without CCD_ prefix"), severity="warning")
                return
            await self._apply_choice(code)
        elif button_id == self._delete_id():
            await self._delete_current()
        elif button_id == "residue_prev":
            self._page = max(0, self._page - 1)
            await self._render_strip()
        elif button_id == "residue_next":
            self._page = min(self._page_count() - 1, self._page + 1)
            await self._render_strip()
        elif button_id == "save_mods":
            self.entity.modifications = list(self.modifications)
            self.dismiss(True)
        elif button_id == "cancel_mods":
            self.dismiss(False)
        elif button_id == "close_mods":
            self.action_save_changes()

    def _select_position(self, position: int) -> None:
        if position < 1 or position > self._total():
            return
        self._position = position
        for button in self.query("#residue_strip Button"):
            button.set_class(button.id == f"residue-{position}", "selected")
        residue = self.entity.sequence[position - 1].upper()
        self._choices = self._choices_for(residue)
        self.query_one(f"#{self._target_id()}", Static).update(f"{position} {residue}")
        select = self.query_one(f"#{self._choice_select_id()}", Select)
        select.set_options([(choice.name, choice.code) for choice in self._choices])
        select.disabled = not self._choices
        existing = self._modification_at(position)
        if existing is not None:
            try:
                select.value = existing.ptm_type if self._is_protein() else existing.modification_type
            except Exception:
                pass
        self.query_one("#ptm_glycan_row").display = False
        self.query_one(f"#{self._delete_id()}", Button).disabled = existing is None

    def _modification_at(self, position: int):
        for item in self.modifications:
            if self._modification_position(item) == position:
                return item
        return None

    async def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "ptm_glycan_root":
            choice = self._choice_for(self.query_one("#ptm_choice", Select).value)
            root = event.value
            if choice is not None and choice.is_glycan and isinstance(root, str) and root:
                await self._apply_choice(root)
            return
        if event.select.id != self._choice_select_id():
            return
        choice = self._choice_for(event.value)
        is_glycan_row = self._is_protein() and self._glycan_row_id() == "ptm_glycan_row"
        self.query_one("#ptm_glycan_row").display = bool(
            is_glycan_row and choice is not None and choice.is_glycan
        )
        if choice is None or choice.is_glycan:
            return
        await self._apply_choice(str(choice.code))

    def _choice_for(self, code: object) -> Optional[ModificationChoice]:
        for choice in self._choices:
            if choice.code == code:
                return choice
        return None

    async def _apply_choice(self, code: str) -> None:
        if self._position is None:
            return
        replacement = self._make_modification(code, self._position)
        kept = [
            item
            for item in self.modifications
            if self._modification_position(item) != self._position
        ]
        self.modifications = sorted(
            kept + [replacement], key=self._modification_position
        )
        self._render_applied()
        await self._render_strip()
        self.query_one(f"#{self._delete_id()}", Button).disabled = False

    async def _delete_current(self) -> None:
        if self._position is None:
            return
        self.modifications = [
            item
            for item in self.modifications
            if self._modification_position(item) != self._position
        ]
        select = self.query_one(f"#{self._choice_select_id()}", Select)
        select.clear()
        self.query_one(f"#{self._delete_id()}", Button).disabled = True
        self._render_applied()
        await self._render_strip()


class PtmEditorScreen(_ModificationEditorBase):
    """Post-translational modifications, mirroring the Server residue strip."""

    def _is_protein(self) -> bool:
        return True

    def _dialog_title(self) -> str:
        return "Post-Translational Modifications"

    def _warning(self) -> str:
        return "Saving protein modifications locks sequence editing."

    def _choices_for(self, residue: str) -> List[ModificationChoice]:
        return protein_choices(residue)

    def _make_modification(self, code: str, position: int):
        return ProteinModification(ptm_type=str(code), ptm_position=position)

    def _modification_position(self, modification) -> int:
        return modification.ptm_position

    def _label_for(self, modification) -> str:
        return protein_modification_label(
            modification.ptm_type, modification.ptm_position, self.entity.sequence
        )


class NucleicAcidModificationEditorScreen(_ModificationEditorBase):
    """Base modifications for DNA/RNA, mirroring the Server residue strip."""

    def _is_protein(self) -> bool:
        return False

    def _dialog_title(self) -> str:
        return "Modifications"

    def _warning(self) -> str:
        return "Saving base modifications locks sequence editing."

    def _choices_for(self, residue: str) -> List[ModificationChoice]:
        if self.entity.entity_type == EntityType.RNA:
            return rna_choices(residue)
        return dna_choices(residue)

    def _make_modification(self, code: str, position: int):
        return NucleicAcidModification(modification_type=code, base_position=position)

    def _modification_position(self, modification) -> int:
        return modification.base_position

    def _label_for(self, modification) -> str:
        return nucleic_modification_label(
            modification.modification_type,
            modification.base_position,
            self.entity.sequence,
        )


class CustomMsaEditorScreen(ModalScreen):
    """Custom MSA dialog: internal MSA (default) or paired/unpaired uploads."""

    CSS = _EDITOR_CSS

    def __init__(self, entity: EntitySpec) -> None:
        super().__init__()
        self.entity = entity

    def _upload_mode(self) -> bool:
        return (
            self.entity.unpaired_msa is not None
            or self.entity.paired_msa is not None
            or self.entity.unpaired_msa_path
            or self.entity.paired_msa_path
        )

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog", classes="msa_dialog"):
            yield Static(tr("Load MSA files"), id="dialog_title")
            yield RadioSet(
                RadioButton(
                    tr("Build MSA during the data pipeline"),
                    value=not self._upload_mode(),
                    id="msa_internal",
                ),
                RadioButton(
                    tr("Use local A3M files"),
                    value=self._upload_mode(),
                    id="msa_upload",
                ),
                RadioButton(tr("Disable MSA"), id="msa_off"),
                RadioButton(tr("A3M text"), id="msa_text"),
                id="msa_mode",
                classes="msa_mode",
            )
            with Vertical(id="msa_uploads"):
                yield Label(tr("Paired MSA path"), id="msa_paired_label")
                yield PathAutocompleteInput(
                    placeholder="/path/to/paired.a3m", id="msa_paired_path"
                )
                yield Label(tr("Unpaired MSA path"), id="msa_unpaired_label")
                yield PathAutocompleteInput(
                    placeholder="/path/to/unpaired.a3m", id="msa_unpaired_path"
                )
            with Vertical(id="msa_text_panel"):
                yield Label(tr("Unpaired A3M text"))
                yield TextArea(id="msa_unpaired_text")
                yield Label(tr("Paired A3M text"), id="msa_paired_text_label")
                yield TextArea(id="msa_paired_text")
            yield Static("", id="msa_status")
            with Horizontal(classes="dialog_actions"):
                yield Button(tr("Discard"), id="cancel_msa")
                yield Button(tr("Close"), id="close_msa")
                yield Button(tr("Save changes"), id="save_msa")

    def on_mount(self) -> None:
        self.load_entity(self.entity)

    def load_entity(self, entity: EntitySpec) -> None:
        """Rebind this cached editor to ``entity`` before it is shown again."""
        self.entity = entity
        self.query_one("#dialog_title", Static).update(tr("Load MSA files"))
        self.query_one("#msa_internal", RadioButton).label = tr("Build MSA during the data pipeline")
        self.query_one("#msa_upload", RadioButton).label = tr("Use local A3M files")
        self.query_one("#save_msa", Button).label = tr("Save changes")
        self.query_one("#cancel_msa", Button).label = tr("Discard")
        self.query_one("#close_msa", Button).label = tr("Close")
        self.query_one("#msa_paired_label", Label).update(tr("Paired MSA path"))
        self.query_one("#msa_unpaired_label", Label).update(tr("Unpaired MSA path"))
        self.query_one("#msa_paired_path", Input).value = entity.paired_msa_path or ""
        self.query_one("#msa_unpaired_path", Input).value = entity.unpaired_msa_path or ""
        self.query_one("#msa_unpaired_text", TextArea).load_text(entity.unpaired_msa or "")
        self.query_one("#msa_paired_text", TextArea).load_text(entity.paired_msa or "")
        index = 0
        if entity.has_unpaired_msa or entity.has_paired_msa:
            index = 1 if entity.unpaired_msa_path or entity.paired_msa_path else 2 if entity.unpaired_msa == "" and entity.paired_msa in (None, "") else 3
        _press_radio(self.query_one("#msa_mode", RadioSet), index)
        self._set_paths_visible(index == 1)
        self.query_one("#msa_text_panel").display = index == 3
        for selector in ("#msa_paired_label", "#msa_paired_path", "#msa_paired_text_label", "#msa_paired_text"):
            self.query_one(selector).display = entity.entity_type == EntityType.PROTEIN
        self._refresh_save_state()

    def _internal_msa(self) -> bool:
        return self.query_one("#msa_mode", RadioSet).pressed_index == 0

    def _set_paths_visible(self, visible: bool) -> None:
        self.query_one("#msa_uploads").display = visible

    def _paths(self) -> tuple[str, str]:
        return (
            self.query_one("#msa_paired_path", Input).value.strip(),
            self.query_one("#msa_unpaired_path", Input).value.strip(),
        )

    def _refresh_save_state(self) -> None:
        index = self.query_one("#msa_mode", RadioSet).pressed_index
        upload = index == 1
        paired, unpaired = self._paths()
        if not upload:
            self.query_one("#save_msa", Button).disabled = False
            self.query_one("#msa_status", Static).update(tr(
                "Build MSA during the data pipeline" if index == 0 else "Disable MSA" if index == 2 else "A3M text"
            ))
            return
        if not paired and not unpaired:
            self.query_one("#save_msa", Button).disabled = True
            self.query_one("#msa_status", Static).update(
                tr("Upload at least one file to continue.")
            )
            return
        missing = [
            path
            for path in (paired, unpaired)
            if path and not Path(path).expanduser().is_file()
        ]
        self.query_one("#save_msa", Button).disabled = bool(missing)
        if missing:
            self.query_one("#msa_status", Static).update(
                f"File not found: {missing[0]}"
            )
        else:
            self.query_one("#msa_status", Static).update(tr("Ready to save."))

    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        if event.radio_set.id == "msa_mode":
            self._set_paths_visible(event.index == 1)
            self.query_one("#msa_text_panel").display = event.index == 3
            self._refresh_save_state()

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id in ("msa_paired_path", "msa_unpaired_path"):
            self._refresh_save_state()

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "cancel_msa":
            self.dismiss(False)
        elif button_id == "save_msa":
            self._save()
        elif button_id == "close_msa":
            self.action_save_changes()

    def action_save_changes(self) -> None:
        self._save()

    def _save(self) -> None:
        index = self.query_one("#msa_mode", RadioSet).pressed_index
        if index in (2, 3):
            self.entity.unpaired_msa = self.query_one("#msa_unpaired_text", TextArea).text if index == 3 else ""
            self.entity.paired_msa = (self.query_one("#msa_paired_text", TextArea).text if index == 3 else "") if self.entity.entity_type == EntityType.PROTEIN else None
            self.entity.unpaired_msa_path = self.entity.paired_msa_path = None
            self.dismiss(True)
            return
        upload = not self._internal_msa()
        if not upload:
            self.entity.unpaired_msa = None
            self.entity.paired_msa = None
            self.entity.unpaired_msa_path = None
            self.entity.paired_msa_path = None
            self.dismiss(True)
            return
        paired, unpaired = self._paths()
        if not paired and not unpaired:
            self.notify(tr("Upload at least one file"), severity="warning")
            return
        try:
            unpaired_text = (
                read_input_text(unpaired)
                if unpaired
                else ""
            )
            paired_text = (
                read_input_text(paired)
                if paired
                else ""
            )
        except (OSError, ValueError) as exc:
            self.notify(f"Unable to read MSA file: {exc}", severity="error")
            return
        self.entity.unpaired_msa = unpaired_text
        self.entity.paired_msa = paired_text if self.entity.entity_type == EntityType.PROTEIN else None
        self.entity.unpaired_msa_path = unpaired or None
        self.entity.paired_msa_path = (paired or None) if self.entity.entity_type == EntityType.PROTEIN else None
        self.dismiss(True)


class TemplateSettingsScreen(ModalScreen):
    """Configure how the job obtains structural templates."""

    CSS = _EDITOR_CSS

    def __init__(self, entity: EntitySpec) -> None:
        super().__init__()
        self.entity = entity
        self.job = None
        self.templates = list(entity.templates or [])
        self._selected: Optional[int] = None
        self._rest = 0

    def compose(self) -> ComposeResult:
        with VerticalScroll(id="dialog"):
            yield Static(tr("Template search"), id="dialog_title")
            yield RadioSet(
                RadioButton(tr("Use PDB templates through date"), id="tpl_date"),
                RadioButton(
                    tr("Use standard PDB cutoff · 30/09/2021"),
                    value=True,
                    id="tpl_default",
                ),
                RadioButton(tr("Disable template search"), id="tpl_off"),
                RadioButton(
                    tr("Provide mapped mmCIF templates"), id="tpl_upload"
                ),
                id="tpl_mode",
            )
            with Horizontal(id="template_date_row"):
                yield Input(placeholder="dd/mm/yyyy", id="template_date")
            with Vertical(id="template_upload_panel"):
                yield Static(tr("Mapping JSON and mmCIF inputs"), id="template_status")
                yield Label(tr("Mapping JSON"), id="mapping_json_label")
                yield PathAutocompleteInput(
                    placeholder="/path/to/query_to_hit.json", id="template_mapping_path"
                )
                yield Label(tr("mmCIF directory"), id="mmcif_directory_label")
                yield PathAutocompleteInput(
                    placeholder="/path/to/templates", id="template_mmcif_dir"
                )
                with Horizontal(classes="dialog_row"):
                    yield Button(tr("Load mapping"), id="load_template_mapping")
                yield Label(tr("Add one template by residue indices"), id="add_template_help")
                yield Select([(tr("None"), "none"), (tr("CIF file"), "file"), (tr("CIF text"), "text")], value="none", allow_blank=False, id="template_source")
                yield PathAutocompleteInput(
                    placeholder="/path/to/template.cif", id="template_path"
                )
                yield Label(tr("Or inline template mmCIF"), id="template_text_label")
                yield TextArea(id="template_mmcif_text")
                with Horizontal(classes="dialog_row"):
                    yield Input(placeholder="Query indices: 0,1,2", id="query_indices")
                    yield Input(
                        placeholder="Template indices: 0,1,2", id="template_indices"
                    )
                with Horizontal(classes="dialog_row"):
                    yield Button(tr("Add template"), id="add_template")
                yield ListView(id="template_list")
                with Horizontal(classes="dialog_row"):
                    yield Button(tr("Remove template"), id="remove_template")
            with Horizontal(classes="dialog_actions"):
                yield Button(tr("Discard"), id="cancel_templates")
                yield Button(tr("Close"), id="close_templates")
                yield Button(tr("Save changes"), id="save_templates")

    def on_mount(self) -> None:
        self._apply_mode(1)
        self._apply_template_source()
        self._refresh_list()
        self.query_one("#remove_template", Button).disabled = True

    def load_entity(self, entity: EntitySpec, job=None) -> None:
        """Rebind this cached editor to ``entity`` before it is shown again."""
        self.entity = entity
        if job is not None:
            self.job = job
        self.templates = list(entity.templates or [])
        self._selected = None
        self.query_one("#dialog_title", Static).update(tr("Template search"))
        radio_labels = [
            "Use PDB templates through date",
            "Use standard PDB cutoff · 30/09/2021",
            "Disable template search",
            "Provide mapped mmCIF templates",
        ]
        for button, label in zip(self.query_one("#tpl_mode", RadioSet).query(RadioButton), radio_labels):
            button.label = tr(label)
        self.query_one("#save_templates", Button).label = tr("Save changes")
        self.query_one("#cancel_templates", Button).label = tr("Discard")
        self.query_one("#close_templates", Button).label = tr("Close")
        self.query_one("#load_template_mapping", Button).label = tr("Load mapping")
        self.query_one("#add_template", Button).label = tr("Add template")
        self.query_one("#remove_template", Button).label = tr("Remove template")
        self.query_one("#template_status", Static).update(tr("Mapping JSON and mmCIF inputs"))
        self.query_one("#mapping_json_label", Label).update(tr("Mapping JSON"))
        self.query_one("#mmcif_directory_label", Label).update(tr("mmCIF directory"))
        self.query_one("#add_template_help", Label).update(tr("Add one template by residue indices"))
        self.query_one("#template_date", Input).value = ""
        self.query_one("#template_mapping_path", Input).value = ""
        self.query_one("#template_mmcif_dir", Input).value = ""
        self.query_one("#template_source", Select).value = "none"
        self._apply_template_source()
        self.query_one("#template_path", Input).value = ""
        self.query_one("#template_mmcif_text", TextArea).load_text("")
        self.query_one("#query_indices", Input).value = ""
        self.query_one("#template_indices", Input).value = ""
        index = 1
        if entity.templates is not None:
            index = 3 if entity.templates else 2
        else:
            override = (
                (self.job.flag_overrides or {}).get("max_template_date")
                if self.job is not None
                else None
            )
            if override:
                index = 0
                self.query_one("#template_date", Input).value = self._to_display_date(
                    str(override)
                )
        _press_radio(self.query_one("#tpl_mode", RadioSet), index)
        self._apply_mode(index)
        self._refresh_list()

    @staticmethod
    def _to_display_date(value: str) -> str:
        try:
            parsed = datetime.strptime(value, "%Y-%m-%d")
        except ValueError:
            return value
        return parsed.strftime("%d/%m/%Y")

    @staticmethod
    def _to_iso_date(value: str) -> str:
        parsed = datetime.strptime(value.strip(), "%d/%m/%Y")
        return parsed.strftime("%Y-%m-%d")

    def _apply_template_source(self) -> None:
        mode = self.query_one("#template_source", Select).value
        text_mode = mode == "text"
        path = self.query_one("#template_path", Input)
        path.display = mode == "file"
        path.disabled = mode != "file"
        self.query_one("#template_text_label").display = text_mode
        text = self.query_one("#template_mmcif_text", TextArea)
        text.display = text_mode
        text.disabled = not text_mode

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "template_source":
            self._apply_template_source()

    def _apply_mode(self, index: int) -> None:
        self.query_one("#template_date_row").display = index == 0
        self.query_one("#template_upload_panel").display = index == 3

    def on_radio_set_changed(self, event: RadioSet.Changed) -> None:
        if event.radio_set.id == "tpl_mode":
            self._apply_mode(event.index)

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
                    Label(f"{source} · {len(template.query_indices)} residue mappings")
                )
            )
        self.query_one("#remove_template", Button).disabled = self._selected is None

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

    def _load_mapping_file(self) -> None:
        mapping_input = self.query_one("#template_mapping_path", Input).value.strip()
        if not mapping_input:
            self.notify("Enter the mapping JSON path", severity="warning")
            return
        try:
            mapping_path = Path(mapping_input).expanduser().resolve(strict=True)
            if not mapping_path.is_file() or mapping_path.suffix.lower() != ".json":
                raise ValueError("Mapping path must point to a .json file")
            with mapping_path.open(encoding="utf-8") as handle:
                mappings = json.load(handle)
            if not isinstance(mappings, list) or not mappings:
                raise ValueError("Mapping JSON must contain a non-empty list")
            directory_input = self.query_one("#template_mmcif_dir", Input).value.strip()
            cif_dir = (
                Path(directory_input).expanduser().resolve(strict=True)
                if directory_input
                else mapping_path.parent
            )
            if not cif_dir.is_dir():
                raise ValueError("mmCIF path must point to a directory")
            loaded = []
            for number, item in enumerate(mappings, start=1):
                if not isinstance(item, dict):
                    raise ValueError(f"Mapping entry {number} must be an object")
                name = item.get("name")
                query_indices = item.get("queryIndices")
                template_indices = item.get("templateIndices")
                if not isinstance(name, str) or not name.strip():
                    raise ValueError(f"Mapping entry {number} requires a template name")
                if (
                    not isinstance(query_indices, list)
                    or not isinstance(template_indices, list)
                    or not query_indices
                    or len(query_indices) != len(template_indices)
                    or any(
                        type(value) is not int or value < 0
                        for value in query_indices + template_indices
                    )
                ):
                    raise ValueError(
                        f"Mapping entry {number} must have equal, non-empty arrays of "
                        "non-negative integer indices"
                    )
                if any(index >= len(self.entity.sequence) for index in query_indices):
                    raise ValueError(
                        f"Mapping entry {number} has a query index outside the protein sequence"
                    )
                mmcif_path = (cif_dir / name).resolve(strict=True)
                if not mmcif_path.is_file():
                    raise ValueError(f"Template mmCIF is not a file: {mmcif_path}")
                loaded.append(
                    TemplateSpec(
                        mmcif_path=str(mmcif_path),
                        query_indices=query_indices,
                        template_indices=template_indices,
                    )
                )
        except (OSError, json.JSONDecodeError, ValueError) as exc:
            self.notify(f"Unable to load template mapping: {exc}", severity="error")
            return
        self.templates.extend(loaded)
        self._selected = None
        self._refresh_list()
        self.notify(
            f"Loaded {len(loaded)} template mapping(s)", severity="information"
        )

    def _add_template(self) -> None:
        source = self.query_one("#template_source", Select).value
        path_input = self.query_one("#template_path", Input).value.strip() if source == "file" else ""
        inline = self.query_one("#template_mmcif_text", TextArea).text if source == "text" else ""
        if bool(path_input) == bool(inline.strip()):
            self.notify(tr("Choose a template file or mmCIF text"), severity="warning")
            return
        try:
            mmcif = read_input_text(path_input) if path_input else inline
        except (OSError, ValueError) as exc:
            self.notify(str(exc), severity="error")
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
            self.notify(
                "Query indices must be within the protein sequence", severity="warning"
            )
            return
        try:
            template = TemplateSpec(mmcif=mmcif, query_indices=query_indices, template_indices=template_indices)
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return
        self.templates.append(template)
        self.query_one("#template_mmcif_text", TextArea).load_text("")
        self._selected = None
        self._refresh_list()
        self.query_one("#template_path", Input).value = ""
        self.query_one("#query_indices", Input).value = ""
        self.query_one("#template_indices", Input).value = ""

    def on_button_pressed(self, event: Button.Pressed) -> None:
        button_id = event.button.id
        if button_id == "load_template_mapping":
            self._load_mapping_file()
        elif button_id in ("btn_upload_template", "add_template"):
            self._add_template()
        elif button_id == "remove_template":
            if self._selected is not None and 0 <= self._selected < len(self.templates):
                del self.templates[self._selected]
                self._selected = None
                self._refresh_list()
        elif button_id == "cancel_templates":
            self.dismiss(False)
        elif button_id == "save_templates":
            self._save()
        elif button_id == "close_templates":
            self.action_save_changes()

    def action_save_changes(self) -> None:
        self._save()

    def _save(self) -> None:
        index = self.query_one("#tpl_mode", RadioSet).pressed_index
        if index == 0:
            raw = self.query_one("#template_date", Input).value
            try:
                iso_date = self._to_iso_date(raw)
            except ValueError:
                self.notify("Enter a valid date as dd/mm/yyyy", severity="error")
                return
            self.entity.templates = None
            if self.job is not None:
                self.job.flag_overrides["max_template_date"] = iso_date
        elif index == 1:
            self.entity.templates = None
            if self.job is not None:
                self.job.flag_overrides.pop("max_template_date", None)
        elif index == 2:
            self.entity.templates = []
        else:
            if not self.templates:
                self.notify(
                    "Load a mapping JSON or add at least one mmCIF template",
                    severity="warning",
                )
                return
            if len(self.templates) > 20:
                self.notify(tr("At most 20 templates are supported"), severity="error")
                return
            self.entity.templates = list(self.templates)
        self.dismiss(True)
