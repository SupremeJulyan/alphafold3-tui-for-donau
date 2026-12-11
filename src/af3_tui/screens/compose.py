"""Entity composition screen (AlphaFold Server-like)."""

from __future__ import annotations

from functools import partial
from pathlib import Path
from typing import Any, Dict, Optional

from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen, Screen
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    RadioButton,
    RadioSet,
    Select,
    Static,
    TextArea,
)

from af3_tui.backend.chemistry import ensure_ids
from af3_tui.backend.ccd import ccd_display, ccd_name, ccd_version, ion_display
from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.config import load_defaults
from af3_tui.backend.json_builder import build_af3_dict, load_jobs_json, parse_fasta
from af3_tui.backend.models import (
    EntitySpec,
    EntityType,
    JobSpec,
    ProteinModification,
    copies_error,
    sequence_error,
)
from af3_tui.backend.modifications import (
    nucleic_modification_label,
    protein_modification_label,
)
from af3_tui.backend.store import JobStore
from af3_tui.path_input import PathAutocompleteInput
from af3_tui.i18n import tr


class BulkSubmitConfirmScreen(ModalScreen[bool]):
    """Confirm an imported batch before submitting it to Donau."""


    CSS = """
    BulkSubmitConfirmScreen { align: center middle; }
    #bulk_confirm { width: 64; height: auto; border: round $primary; padding: 1 2; }
    #bulk_confirm_message { height: auto; margin-bottom: 1; }
    #bulk_confirm_actions { height: auto; align-horizontal: right; }
    #bulk_confirm_actions Button { margin-left: 1; }
    """

    def __init__(self, count: int, *, split_seeds: bool = False) -> None:
        super().__init__()
        self.count = count
        self.split_seeds = split_seeds

    def compose(self):
        noun = "job" if self.count == 1 else "jobs"
        with Vertical(id="bulk_confirm"):
            yield Label(
                tr("Split by seed and submit {count} jobs to Donau?", count=self.count)
                if self.split_seeds
                else f"Submit {self.count} imported {noun} to Donau?",
                id="bulk_confirm_message",
            )
            with Horizontal(id="bulk_confirm_actions"):
                yield Button(
                    tr("Keep first seed") if self.split_seeds else "Cancel",
                    id="btn_bulk_cancel",
                )
                yield Button(
                    tr("Split and submit") if self.split_seeds else f"Submit {self.count} {noun}",
                    id="btn_bulk_submit",
                )

    def on_button_pressed(self, event: Button.Pressed) -> None:
        if event.button.id == "btn_bulk_cancel":
            self.dismiss(False)
        elif event.button.id == "btn_bulk_submit":
            self.dismiss(True)

    def action_cancel(self) -> None:
        self.dismiss(False)


class ComposeScreen(Screen):

    CSS = """
    ComposeScreen { layout: vertical; layers: base overlay; }
    #title { text-style: bold; padding: 1 2; }
    #main { height: 1fr; padding: 0 2; }
    #hint { height: auto; border: solid $primary; padding: 1 2; margin-bottom: 1; color: $text-muted; }
    #composer_quota { width: 1fr; height: auto; text-align: left; }
    #editor_help { display: none; height: auto; padding: 0 2; color: $text-muted; }
    #btn_about_editor { margin-bottom: 1; }
    #top_actions { height: auto; align-horizontal: right; }
    #entity_workspace { layout: grid; grid-size: 2 1; grid-columns: 1fr 1fr; grid-gutter: 0 2; grid-rows: auto; height: auto; }
    #entity_order { width: 1fr; margin-right: 2; }
    #entity_add { width: 1fr; }
    #import_form_row { height: auto; }
    #entity_sidebar { height: 100%; min-height: 8; }
    #entity_order { height: auto; }
    #import_file_actions { height: auto; align-horizontal: right; }
    #entity_order Button, #entity_add Button,
    #import_file_actions Button { width: 1fr; min-width: 0; height: 3; }
    #import_file_actions Button { max-width: 18; }
    #btn_clear, #btn_import { margin-right: 0; }
    #entity_list { position: absolute; height: 100%; width: 100%; border: round $primary; }
    #empty_entities { color: $text-muted; padding: 1 2; }
    #entity_add { height: auto; align-horizontal: right; }
    #import_form { width: 100%; height: auto; border: round $primary; padding: 1; }
    #import_title { text-style: bold; height: auto; }
    #import_path { width: 1fr; }
    #main_actions { height: auto; align-horizontal: right; border-top: solid $panel; padding-top: 1; }
    #main_actions Button { width: 1fr; min-width: 10; }
    #job_workflow_help { height: auto; color: $text-muted; padding: 0 0 1 0; }
    #editor_actions { height: auto; }
    #more_menu {
        position: absolute;
        width: 28;
        height: auto;
        display: block;
        visibility: hidden;
        layer: overlay;
        background: $surface;
        border: solid $primary;
    }
    #more_menu Button { width: 100%; }
    #editor { height: 100%; width: 100%; border: round $primary; padding: 1; }
    #entity_fields { height: auto; }
    #entity_metadata { width: 1fr; min-width: 16; height: auto; margin-right: 1; }
    #type_field, #copies_field, #sequence_field { height: auto; }
    #sequence_field { width: 3fr; }
    #copies_label, #entity_type_label, #sequence_label { height: 1; }
    #ent_type { width: 1fr; border: none; }
    SelectCurrent, SelectOverlay, RadioSet { border: round $primary; }
    #ent_type SelectCurrent, #ent_copies { height: 3; }
    #ent_sequence, #ent_ccd_code { width: 1fr; height: 7; }
    #sequence_error, #copies_error { height: auto; }
    #locked_hint { height: auto; }
    #ccd_version { height: auto; color: $text-muted; }
    #ccd_status { height: auto; }
    #import_form Horizontal { height: auto; }
    #import_status { height: auto; color: $text-muted; width: 1fr; }
    #import_results { height: auto; color: $text-muted; }

    .row { height: auto; margin-bottom: 1; }
    .error { color: $error; }
    .muted { color: $text-muted; }
    """

    def __init__(self, job: JobSpec) -> None:
        super().__init__()
        self.job = job
        self._selected: Optional[int] = None
        self._adding_new_entity = False
        self._editor_open = False
        self._import_jobs: list[JobSpec] = []
        self._draft_save_timer = None

    def compose(self) -> ComposeResult:
        defaults = load_defaults()
        ligands = defaults.get("ligand_ccd_choices") or ["ATP"]
        ions = defaults.get("ion_choices") or ["MG"]

        yield Header()
        with VerticalScroll(id="main"):
            with Horizontal(id="top_actions", classes="row"):
                yield Static(id="composer_quota")
            yield Static(tr("ENTITIES"), id="inputs_title")
            with Horizontal(id="entity_workspace"):
                with Vertical(id="entity_sidebar"):
                    yield Static(tr("Workspace empty · add a component to begin."), id="empty_entities")
                    yield ListView(id="entity_list")
                with Vertical(id="editor"):
                    with Horizontal(id="entity_fields"):
                        with Vertical(id="entity_metadata"):
                            with Vertical(id="copies_field"):
                                yield Label(tr("Copies"), id="copies_label")
                                yield Input(value="1", id="ent_copies", type="integer")
                            with Vertical(id="type_field"):
                                yield Label(tr("Entity type"), id="entity_type_label")
                                yield Select(
                                    [
                                        (tr("Protein"), EntityType.PROTEIN),
                                        (tr("DNA"), EntityType.DNA),
                                        (tr("RNA"), EntityType.RNA),
                                        (tr("Ligand"), EntityType.LIGAND),
                                        (tr("Ion"), EntityType.ION),
                                        (tr("CCD Code"), EntityType.CCD_CODE),
                                    ],
                                    value=EntityType.PROTEIN,
                                    allow_blank=False,
                                    id="ent_type",
                                )
                                yield Label("", id="copies_error")
                        with Vertical(id="sequence_field"):
                            yield Label("", id="sequence_label")
                            yield TextArea(id="ent_sequence", placeholder=tr("Paste sequence or FASTA"))
                            yield Label("", id="locked_hint")
                            yield Label("", id="sequence_error")
                            yield Label(tr("Ligand definition"), id="ligand_mode_label")
                            yield Select([(tr("None"), "none"), (tr("CCD components"), "ccd"), ("SMILES", "smiles")], value="none", allow_blank=False, id="ent_ligand_mode")
                            yield Label(tr("Ligand CCD"), id="ligand_ccd_label")
                            yield Select(
                                [(ccd_display(c), c) for c in ligands],
                                id="ent_ccd", prompt=tr("None"),
                                allow_blank=True,
                            )
                            yield Label(tr("Enter SMILES (ligand)"), id="smiles_label")
                            yield Input(id="ent_smiles", placeholder="optional SMILES")
                            yield Label(tr("CCD Code"), id="ccd_code_label")
                            yield Input(id="ent_ccd_code", placeholder="e.g. ATP")
                            yield Label(f"CCD version: {ccd_version()}", id="ccd_version")
                            yield Label("", id="ccd_status")
                            yield Label(tr("Ion CCD"), id="ion_label")
                            yield Select(
                                [(ion_display(c), c) for c in ions],
                                id="ent_ion", prompt=tr("None"),
                                allow_blank=True,
                            )
            with Horizontal(id="editor_actions", classes="row"):
                with Horizontal(id="entity_order"):
                    yield Button(tr("Move up"), id="btn_move_up")
                    yield Button(tr("Move down"), id="btn_move_down")
                    yield Button(tr("Delete"), id="btn_delete")
                    yield Button(tr("Reset form"), id="btn_clear")
                with Horizontal(id="entity_add"):
                    yield Button(tr("Chemistry settings"), id="btn_job_chemistry")
                    yield Button(tr("New"), id="btn_add_entity")
                    yield Button(tr("Options"), id="btn_more")
                    yield Button(tr("Load JSON"), id="btn_import")
            with Horizontal(id="import_form_row"):
                with Vertical(id="import_form", classes="row"):
                    yield Static(tr("Import job file"), id="import_title")
                    yield Static(tr("Format"), id="import_format_label")
                    yield RadioSet(
                        RadioButton(tr("alphafold server"), value=True, id="import_server"),
                        RadioButton("run_alphafold.py", id="import_alphafold"),
                        id="import_format",
                    )
                    yield PathAutocompleteInput(
                        id="import_path", placeholder=tr("Path to JSON file")
                    )
                    with Horizontal(id="import_file_actions"):
                        yield Button(tr("Open"), id="btn_import_confirm")
                        yield Button(tr("Close"), id="btn_import_cancel")
                    yield Static("", id="import_status")
                    yield Static("", id="import_results")
            with Horizontal(id="main_actions", classes="row"):
                yield Button(tr("Job Lists"), id="btn_history")
                yield Button(tr("Save Draft"), id="btn_save_draft")
                yield Button(tr("Review and Submit"), id="btn_preview")
                yield Button(tr("Settings"), id="btn_advanced")
                yield Button(tr("Quit"), id="btn_quit")
            yield Static(self._job_workflow_help(), id="job_workflow_help", markup=False)

        with VerticalScroll(id="more_menu"):
            yield Button(tr("Chain identity and description"), id="btn_entity_details")
            yield Button(tr("Ligand definition"), id="btn_ligand_definition")
            yield Button(tr("Protein modifications"), id="btn_ptms")
            yield Button(tr("Custom MSA"), id="btn_custom_msa")
            yield Button(tr("Template search"), id="btn_template_settings")
            yield Button(tr("Base modifications"), id="btn_modifications")
            yield Button(tr("Reverse DNA"), id="btn_reverse_complement")
            yield Button(tr("Reset options"), id="btn_clear_options")
            yield Button(tr("Close"), id="btn_close_options")


    @staticmethod
    def _job_workflow_help() -> str:
        submit_steps = (
            "Add the required entities and fill in their inputs, or import a job JSON file.",
            "Choose {review}, then verify the job name, queue, AF3 execution script version, seed, and input summary.",
            "Choose {submit}. After a successful submission, the job list opens automatically.",
        )
        view_steps = (
            "Open {jobs}. Search by job name or filter by status if needed.",
            "Select a job on the left to see its status, logs, and details on the right.",
            "Use {refresh} to update the list, or {export} when results are available.",
        )
        labels = dict(
            review=tr("Review and Submit"), submit=tr("Submit to Donau"),
            jobs=tr("Job Lists"), refresh=tr("Refresh"), export=tr("Export ZIP"),
        )
        sections = (("Submit a job", submit_steps), ("View job details", view_steps))
        blocks = []
        for title, steps in sections:
            lines = [tr(title)]
            lines.extend(f"{i}. {tr(step, **labels)}" for i, step in enumerate(steps, 1))
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def refresh_language(self) -> None:
        self.query_one("#job_workflow_help", Static).update(self._job_workflow_help())
        self.query_one("#inputs_title", Static).update(tr("ENTITIES"))
        self.query_one("#empty_entities", Static).update(
            tr("Workspace empty · add a component to begin.")
        )
        self.query_one("#import_title", Static).update(tr("Import job file"))
        self.query_one("#import_format_label", Static).update(tr("Format"))
        labels = {
            "#btn_import": "Load JSON",
            "#btn_clear": "Reset form",
            "#btn_import_confirm": "Open",
            "#btn_import_cancel": "Close",
            "#btn_add_entity": "New",
            "#btn_more": "Options",
            "#btn_preview": "Review and Submit",
            "#btn_save_draft": "Save Draft",
            "#btn_history": "Job Lists",
            "#btn_advanced": "Settings",
            "#btn_quit": "Quit",
            "#btn_entity_details": "Chain identity and description",
            "#btn_ligand_definition": "Ligand definition",
            "#btn_job_chemistry": "Chemistry settings",
            "#btn_ptms": "Protein modifications",
            "#btn_custom_msa": "Custom MSA",
            "#btn_template_settings": "Template search",
            "#btn_modifications": "Base modifications",
            "#btn_reverse_complement": "Reverse DNA",
            "#btn_clear_options": "Reset options",
            "#btn_move_up": "Move up",
            "#btn_move_down": "Move down",
            "#btn_delete": "Delete",
            "#btn_close_options": "Close",
        }
        for selector, label in labels.items():
            self.query_one(selector, Button).label = tr(label)
        self.query_one("#entity_type_label", Label).update(tr("Entity type"))
        self.query_one("#copies_label", Label).update(tr("Copies"))
        self.query_one("#ligand_ccd_label", Label).update(tr("Ligand CCD"))
        self.query_one("#smiles_label", Label).update(tr("Enter SMILES (ligand)"))
        self.query_one("#ccd_code_label", Label).update(tr("CCD Code"))
        self.query_one("#ion_label", Label).update(tr("Ion CCD"))
        self.query_one("#ent_type", Select).set_options([
            (tr("Protein"), EntityType.PROTEIN), (tr("DNA"), EntityType.DNA),
            (tr("RNA"), EntityType.RNA), (tr("Ligand"), EntityType.LIGAND),
            (tr("Ion"), EntityType.ION), (tr("CCD Code"), EntityType.CCD_CODE),
        ])
        self.query_one("#ent_sequence", TextArea).placeholder = tr("Paste sequence or FASTA")
        self._refresh_quota()

    def on_mount(self) -> None:
        self.query_one("#import_form").display = False
        self._refresh_quota()
        self._set_more_menu_visible(False)
        self._refresh_list()
        if self.job.entities:
            self._selected = 0
            self.query_one("#entity_list", ListView).index = 0
            self._load_editor(0)
        else:
            self._update_editor_fields()
            self._refresh_validation()

    def load_spec(self, spec: JobSpec) -> None:
        """Replace the composer contents with ``spec`` and refresh all widgets."""
        self.job.name = spec.name
        self.job.entities = [entity.model_copy(deep=True) for entity in spec.entities]
        self.job.model_seeds = list(spec.model_seeds)
        self.job.run_inference = spec.run_inference
        self.job.af3_version = spec.af3_version
        self.job.use_sharded_search = spec.use_sharded_search
        self.job.flag_overrides = dict(spec.flag_overrides)
        self.job.dsub = spec.dsub.model_copy(deep=True)
        self.job.model_dir = spec.model_dir
        self.job.jobs_root = spec.jobs_root
        self.job.dialect = spec.dialect
        self.job.version = spec.version
        self.job.bonded_atom_pairs = list(spec.bonded_atom_pairs)
        self.job.user_ccd = spec.user_ccd
        self.job.user_ccd_path = spec.user_ccd_path
        ensure_ids(self.job)
        self._adding_new_entity = False
        self._selected = 0 if self.job.entities else None
        self._editor_open = True
        self._set_more_menu_visible(False)
        self._refresh_list()
        if self._selected is None:
            self._reset_editor()
        else:
            self.query_one("#entity_list", ListView).index = self._selected
            self._load_editor(self._selected)
        self._update_editor_fields()
        self._refresh_validation()


    def _entity_item(self, index: int) -> ListItem:
        ent = self.job.entities[index]
        details = self._entity_options_summary(ent)
        text = f"[{index}] {ent.label()}"
        if details:
            text += f"  ·  {details}"
        return ListItem(Label(text))

    def _entity_options_summary(self, ent: EntitySpec) -> str:
        details = []
        if ent.ids:
            details.append(",".join(ent.ids))
        if ent.description:
            details.append(ent.description)
        if len(ent.component_codes) > 1:
            details.append(" + ".join(ent.component_codes))
        if ent.modifications:
            details.append(self._modifications_summary(ent))
        if ent.unpaired_msa is not None or ent.paired_msa is not None:
            files = []
            if ent.paired_msa:
                files.append("paired MSA")
            if ent.unpaired_msa:
                files.append("unpaired MSA")
            details.append("Custom MSA: " + (", ".join(files) or "uploaded"))
        if ent.templates is not None:
            details.append(
                "Templates off" if not ent.templates else f"Templates: {len(ent.templates)}"
            )
        return " · ".join(details)

    def _sync_list_state(self) -> None:
        if self._selected is not None and self._selected >= len(self.job.entities):
            self._selected = None
        self.query_one("#empty_entities", Static).display = not self.job.entities and not self._editor_open
        self.query_one("#editor").display = self._editor_open
        self.query_one("#btn_more", Button).display = self._editor_open
        self.query_one("#entity_list", ListView).display = bool(self.job.entities)
        self._update_more_options()

    def _refresh_list(self) -> None:
        ensure_ids(self.job)
        lv = self.query_one("#entity_list", ListView)
        lv.clear()
        for i in range(len(self.job.entities)):
            lv.append(self._entity_item(i))
        self._sync_list_state()

    def _append_list_item(self) -> None:
        """Append one row instead of rebuilding the whole entity list."""
        self.query_one("#entity_list", ListView).append(
            self._entity_item(len(self.job.entities) - 1)
        )
        self._sync_list_state()

    def _update_list_item(self, index: int) -> None:
        """Refresh a single row (index, label, modification summary)."""
        lv = self.query_one("#entity_list", ListView)
        if index >= len(lv.children):
            self._refresh_list()
            return
        label = next(iter(lv.children[index].query(Label)), None)
        if label is not None:
            ent = self.job.entities[index]
            summary = self._entity_options_summary(ent)
            text = f"[{index}] {ent.label()}"
            if summary:
                text += f"  ·  {summary}"
            label.update(text)
        self._sync_list_state()

    def _load_editor(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.job.entities):
            return
        ent = self.job.entities[idx]
        self._adding_new_entity = False
        self._editor_open = True
        self._sync_list_state()
        self.query_one("#ent_type", Select).value = ent.entity_type
        self.query_one("#ent_copies", Input).value = str(ent.copies)
        self.query_one("#ent_sequence", TextArea).text = ent.sequence
        self._update_sequence_placeholder()
        self.query_one("#ent_ligand_mode", Select).value = "smiles" if ent.smiles else "ccd" if ent.component_codes else "none"
        self.query_one("#ent_smiles", Input).value = ent.smiles
        self.query_one("#ent_ccd_code", Input).value = ent.ccd_code
        ccd_sel = self.query_one("#ent_ccd", Select)
        ion_sel = self.query_one("#ent_ion", Select)
        ccd_sel.clear()
        ion_sel.clear()
        if ent.entity_type == EntityType.LIGAND and ent.ccd_code:
            choices = list(load_defaults().get("ligand_ccd_choices") or ["ATP"])
            if ent.ccd_code not in choices:
                choices.append(ent.ccd_code)
            ccd_sel.set_options([(ccd_display(code), code) for code in choices])
            try:
                ccd_sel.value = ent.ccd_code
            except Exception:
                pass
        if ent.entity_type == EntityType.ION and ent.ccd_code:
            try:
                ion_sel.value = ent.ccd_code
            except Exception:
                pass
        self._update_editor_fields()
        self._update_more_options()
        self._refresh_validation()

    def _existing_entity_options(self, entity_type: EntityType, sequence: str) -> Dict[str, Any]:
        if (
            self._adding_new_entity
            or self._selected is None
            or self._selected >= len(self.job.entities)
        ):
            return {}
        current = self.job.entities[self._selected]
        if current.entity_type != entity_type or current.sequence != sequence:
            return {}
        return {
            "unpaired_msa": current.unpaired_msa,
            "paired_msa": current.paired_msa,
            "unpaired_msa_path": current.unpaired_msa_path,
            "paired_msa_path": current.paired_msa_path,
            "modifications": current.modifications,
            "templates": current.templates,
            "prepared_search_query": current.prepared_search_query,
        }

    def _editor_entity_type(self) -> EntityType:
        value = self.query_one("#ent_type", Select).value
        return value if isinstance(value, EntityType) else EntityType.PROTEIN

    def _read_editor(self, sequence: Optional[str] = None) -> EntitySpec:
        entity_type = self._editor_entity_type()
        copies_raw = (self.query_one("#ent_copies", Input).value or "").strip()
        try:
            copies = int(copies_raw)
        except ValueError:
            copies = 0
        if copies < 1:
            raise ValueError("Below 1")
        if sequence is None:
            sequence = self._editor_sequence()
        ligand_mode = self.query_one("#ent_ligand_mode", Select).value
        smiles = self.query_one("#ent_smiles", Input).value.strip() if ligand_mode == "smiles" else ""
        ccd_val = self.query_one("#ent_ccd", Select).value
        ion_val = self.query_one("#ent_ion", Select).value
        ccd_code = self.query_one("#ent_ccd_code", Input).value.strip()
        ccd = ccd_val if isinstance(ccd_val, str) else ""
        ion = ion_val if isinstance(ion_val, str) else ""
        extra = self._existing_entity_options(entity_type, sequence)
        if self._selected is not None and not self._adding_new_entity and self._selected < len(self.job.entities):
            current = self.job.entities[self._selected]
            ids = list(current.ids[:copies])
            removed = set(current.ids[copies:])
            if any(atom[0] in removed for bond in self.job.bonded_atom_pairs for atom in bond):
                raise ValueError(tr("Remove covalent bonds before reducing copies"))
            used = {value for entity in self.job.entities for value in entity.ids}
            from af3_tui.backend.models import chain_ids
            for value in chain_ids(sum(e.copies for e in self.job.entities) + copies):
                if len(ids) >= copies:
                    break
                if value not in used:
                    ids.append(value)
                    used.add(value)
            extra.update(ids=ids, description=current.description)
            if current.entity_type == entity_type and current.ccd_code == (ion if entity_type == EntityType.ION else ccd_code if entity_type == EntityType.CCD_CODE else ccd):
                extra["ccd_codes"] = list(current.ccd_codes)
        if entity_type == EntityType.ION:
            return EntitySpec(
                entity_type=entity_type, ccd_code=ion, copies=copies, **extra
            )
        if entity_type == EntityType.CCD_CODE:
            return EntitySpec(
                entity_type=entity_type, ccd_code=ccd_code, copies=copies, **extra
            )
        if entity_type == EntityType.LIGAND:
            if ligand_mode != "ccd":
                ccd = ""
                extra.pop("ccd_codes", None)
            return EntitySpec(
                entity_type=entity_type,
                ccd_code=ccd,
                smiles=smiles,
                copies=copies,
                **extra,
            )
        return EntitySpec(
            entity_type=entity_type,
            sequence=sequence,
            copies=copies,
            **extra,
        )

    def _update_editor_fields(self) -> None:
        entity_type = self._editor_entity_type()
        ligand = entity_type == EntityType.LIGAND
        smiles_mode = self.query_one("#ent_ligand_mode", Select).value == "smiles"
        ccd_mode = self.query_one("#ent_ligand_mode", Select).value == "ccd"
        visible = {
            "ligand_mode_label": ligand,
            "ent_ligand_mode": ligand,
            "sequence_label": entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA),
            "ent_sequence": entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA),
            "ligand_ccd_label": ligand and ccd_mode,
            "ent_ccd": ligand and ccd_mode,
            "smiles_label": ligand and smiles_mode,
            "ent_smiles": ligand and smiles_mode,
            "ccd_code_label": entity_type == EntityType.CCD_CODE,
            "ent_ccd_code": entity_type == EntityType.CCD_CODE,
            "ccd_version": entity_type == EntityType.CCD_CODE,
            "ccd_status": entity_type == EntityType.CCD_CODE,
            "locked_hint": entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA),
            "sequence_error": entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA),
            "ion_label": entity_type == EntityType.ION,
            "ent_ion": entity_type == EntityType.ION,
        }
        for widget_id, shown in visible.items():
            self.query_one(f"#{widget_id}").display = shown
        self.query_one("#ent_ccd", Select).disabled = not (ligand and ccd_mode)
        self.query_one("#ent_smiles", Input).disabled = not (ligand and smiles_mode)
        self._update_sequence_placeholder()

    def _update_sequence_placeholder(self) -> None:
        entity_type = self._editor_entity_type()
        placeholders = {
            EntityType.PROTEIN: tr("Protein sequence (plain text or FASTA)"),
            EntityType.DNA: tr("DNA sequence (5′ to 3′)"),
            EntityType.RNA: tr("RNA sequence (5′ to 3′)"),
        }
        label = placeholders.get(entity_type, "")
        self.query_one("#sequence_label", Label).update(label)
        self.query_one("#ent_sequence", TextArea).placeholder = (
            "Input" if entity_type == EntityType.PROTEIN else label
        )

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id in ("ent_type", "ent_ligand_mode"):
            self._update_editor_fields()
            self._update_more_options()
        if event.select.id in ("ent_type", "ent_ccd", "ent_ion", "ent_ligand_mode"):
            self._refresh_validation()

    def _update_more_options(self, sequence: Optional[str] = None) -> None:
        entity_type = self._editor_entity_type()
        # More always belongs to the entity currently shown in the editor. While
        # adding a new entity, _selected may still point at the previous row.
        if sequence is None:
            sequence = self._editor_sequence()
        if entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA):
            sequence_valid = bool(sequence) and sequence_error(entity_type, sequence) is None
        else:
            sequence_valid = False

        self.query_one("#btn_ligand_definition", Button).display = entity_type in (EntityType.LIGAND, EntityType.CCD_CODE)
        self.query_one("#btn_more", Button).disabled = False
        protein_option_ids = ("#btn_ptms", "#btn_template_settings")
        for button_id in protein_option_ids:
            button = self.query_one(button_id, Button)
            button.display = entity_type == EntityType.PROTEIN
            button.disabled = not (entity_type == EntityType.PROTEIN and sequence_valid)

        msa_button = self.query_one("#btn_custom_msa", Button)
        msa_button.display = entity_type in (EntityType.PROTEIN, EntityType.RNA)
        msa_button.disabled = not sequence_valid
        nucleotide_type = entity_type in (EntityType.DNA, EntityType.RNA)
        modifications = self.query_one("#btn_modifications", Button)
        modifications.display = nucleotide_type
        modifications.disabled = not (nucleotide_type and sequence_valid)

        reverse_complement = self.query_one("#btn_reverse_complement", Button)
        reverse_complement.display = entity_type == EntityType.DNA
        reverse_complement.disabled = not (
            entity_type == EntityType.DNA and sequence_valid
        )

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        if event.text_area.id == "ent_sequence":
            sequence = self._editor_sequence()
            self._update_more_options(sequence)
            self._refresh_validation(sequence)

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id in ("ent_copies", "ent_ccd_code", "ent_smiles"):
            self._refresh_validation()

    def _schedule_draft_save(self) -> None:
        if not self.is_mounted:
            return
        if self._draft_save_timer is not None:
            self._draft_save_timer.stop()
        self._draft_save_timer = self.set_timer(0.4, self._persist_current_draft)

    def _persist_current_draft(self) -> bool:
        self._draft_save_timer = None
        spec = self.job.model_copy(deep=True)
        try:
            entity = self._read_editor()
        except (ValueError, TypeError):
            entity = None
        if entity is not None and self._entity_has_input(entity):
            if (
                self._selected is not None
                and not self._adding_new_entity
                and self._selected < len(spec.entities)
            ):
                spec.entities[self._selected] = entity
            else:
                spec.entities.append(entity)
        try:
            root = Path(spec.jobs_root).expanduser() if spec.jobs_root else None
            JobStore(root=root).save_current_draft(spec)
        except (OSError, ValueError, TypeError):
            return False
        return True

    def _refresh_quota(self) -> None:
        try:
            root = Path(self.job.jobs_root).expanduser() if self.job.jobs_root else None
            remaining = JobStore(root=root).remaining_jobs()
        except (OSError, ValueError):
            label = tr("Unavailable")
        else:
            label = tr("Unlimited") if remaining is None else str(remaining)
        quota = tr("Quota: {value}", value=label)
        token_limit = tr("Token limit: Unlimited")
        self.query_one("#composer_quota", Static).update(f"{quota} · {token_limit}")

    def on_screen_resume(self) -> None:
        if not self.is_mounted:
            return
        self._refresh_quota()
        if self._selected is not None and self._selected < len(self.job.entities):
            self._update_list_item(self._selected)
        else:
            self._sync_list_state()
        self._refresh_validation()

    def _editor_sequence(self) -> str:
        entries = parse_fasta(self.query_one("#ent_sequence", TextArea).text)
        return entries[0][1].upper() if entries else ""

    def _editor_copies(self) -> Optional[int]:
        raw = (self.query_one("#ent_copies", Input).value or "").strip()
        try:
            return int(raw)
        except ValueError:
            return None

    def _refresh_validation(self, sequence: Optional[str] = None) -> None:
        if sequence is None:
            sequence = self._editor_sequence()
        entity_type = self._editor_entity_type()
        polymer = entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA)

        sequence_label = self.query_one("#sequence_error", Label)
        sequence_message = (
            sequence_error(entity_type, sequence) if polymer else None
        ) or ""
        sequence_label.update(sequence_message)
        sequence_label.display = bool(sequence_message)

        copies_label = self.query_one("#copies_error", Label)
        copies = self._editor_copies()
        copies_message = copies_error(copies, entity_type) if copies is not None else "Below 1"
        copies_label.update(copies_message or "")
        copies_label.display = bool(copies_message)

        status = self.query_one("#ccd_status", Label)
        status.display = entity_type == EntityType.CCD_CODE
        if entity_type == EntityType.CCD_CODE:
            code = self.query_one("#ent_ccd_code", Input).value.strip().upper()
            name = ccd_name(code) if code else None
            status.update(name or (tr("CCD code not found in the local dictionary.") if code else ""))
            status.set_class(bool(code and not name), "error")

        self._apply_sequence_lock()
        try:
            entity = self._read_editor(sequence)
        except ValueError:
            ready = False
        else:
            if self._entity_has_input(entity):
                ready = not (sequence_message or copies_message) and (
                    entity_type != EntityType.CCD_CODE or bool(entity.component_codes)
                )
            else:
                ready = bool(self.job.entities) and (
                    self._selected is None or self._adding_new_entity
                )
        for button_id in ("#btn_save_draft", "#btn_preview"):
            self.query_one(button_id, Button).disabled = not ready

    def _apply_sequence_lock(self) -> None:
        ent = (
            self.job.entities[self._selected]
            if self._selected is not None
            and not self._adding_new_entity
            and self._selected < len(self.job.entities)
            else None
        )
        locked = bool(ent is not None and ent.modifications)
        self.query_one("#ent_sequence", TextArea).read_only = locked
        hint = self.query_one("#locked_hint", Label)
        if locked and ent.entity_type == EntityType.PROTEIN:
            hint.update("Saving protein modifications locks sequence editing.")
        elif locked:
            hint.update(
                "Saving base modifications locks sequence editing."
            )
        else:
            hint.update("")
        hint.display = locked

    def _modifications_summary(self, ent: EntitySpec) -> str:
        parts = []
        for item in ent.modifications:
            if isinstance(item, ProteinModification):
                parts.append(
                    protein_modification_label(item.ptm_type, item.ptm_position, ent.sequence)
                )
            else:
                parts.append(
                    nucleic_modification_label(
                        item.modification_type, item.base_position, ent.sequence
                    )
                )
        return " · ".join(parts)

    def _open_import_form(self) -> None:
        self._import_jobs = []
        self._set_import_status("", 0)
        results = self.query_one("#import_results", Static)
        results.update("")
        results.display = False
        self.query_one("#import_form").display = True
        self.query_one("#import_path", Input).focus()

    def _close_import_form(self) -> None:
        self._import_jobs = []
        self.query_one("#import_path", Input).value = ""
        self._set_import_status("", 0)
        results = self.query_one("#import_results", Static)
        results.update("")
        results.display = False
        self.query_one("#import_form").display = False
        self.query_one("#btn_import", Button).focus()

    def _set_import_status(self, message: str, count: int) -> None:
        status = self.query_one("#import_status", Static)
        status.update(message)
        status.display = bool(message)

    def _parse_import(self) -> bool:
        results = self.query_one("#import_results", Static)
        results.update("")
        results.display = False
        path_s = self.query_one("#import_path", Input).value.strip()
        if not path_s:
            self._set_import_status("Provide a JSON path", 0)
            return False
        expected_dialect = (
            "alphafoldserver"
            if self.query_one("#import_format", RadioSet).pressed_index == 0
            else "alphafold3"
        )
        try:
            entries = load_jobs_json(Path(path_s), expected_dialect=expected_dialect)
        except Exception as exc:
            self._import_jobs = []
            self._set_import_status(f"Import failed: {exc}", 0)
            return False
        self._import_jobs = [entry.job for entry in entries if entry.job is not None]
        invalid = [entry for entry in entries if entry.job is None]
        if invalid:
            first = invalid[0]
            message = (
                f"{len(self._import_jobs)} of {len(entries)} valid · "
                f"job {first.index}: {first.error}"
            )
            if len(invalid) > 1:
                message += f" (+{len(invalid) - 1} more)"
        else:
            message = f"{len(self._import_jobs)} job(s) ready to load"
        self._set_import_status(message, len(self._import_jobs))
        return bool(self._import_jobs)

    def _confirm_import_submission(self) -> None:
        if not self._import_jobs:
            self._set_import_status(tr("No job entries available for import."), 0)
            return
        self.app.push_screen(
            BulkSubmitConfirmScreen(len(self._import_jobs)), self._on_bulk_confirmed
        )

    def _on_bulk_confirmed(self, confirmed: bool) -> None:
        if confirmed:
            self._submit_imported_jobs()

    def _finish_import(self, imported: list[JobSpec], split: bool) -> None:
        if split:
            jobs = []
            for job in imported:
                if len(job.model_seeds) <= 1:
                    jobs.append(job)
                    continue
                for index, seed in enumerate(job.model_seeds, start=1):
                    clone = job.model_copy(deep=True)
                    suffix = f"_seed_{index}"
                    clone.name = job.name[:120 - len(suffix)] + suffix
                    clone.model_seeds = [seed]
                    jobs.append(clone)
            self._import_jobs = jobs
            self._submit_imported_jobs()
            return

        imported[0].dsub.queue = self.job.dsub.queue
        self.load_spec(imported[0])
        additional = imported[1:]
        saved_additional = 0
        if additional:
            try:
                root = (
                    Path(self.job.jobs_root).expanduser()
                    if self.job.jobs_root
                    else None
                )
                store = JobStore(root=root)
                for job in additional:
                    store.save_draft(job)
                    saved_additional += 1
            except OSError as exc:
                self.notify(
                    f"Loaded {imported[0].name}; could not save all additional jobs: {exc}",
                    severity="warning",
                )
        self._close_import_form()
        if additional:
            self.notify(
                f"Loaded {imported[0].name} in the editor; saved "
                f"{saved_additional} additional job(s) as drafts"
            )
        else:
            self.notify(f"Loaded {imported[0].name} in the editor")

    def _submit_imported_jobs(self) -> None:
        if not self._import_jobs:
            self._set_import_status(tr("No job entries available for import."), 0)
            return
        store = (
            JobStore(root=Path(self.job.jobs_root).expanduser())
            if self.job.jobs_root
            else JobStore()
        )
        submitter = DsubSubmitter(store)
        lines = []
        succeeded = 0
        for index, job in enumerate(self._import_jobs, start=1):
            try:
                result = submitter.submit(job)
            except Exception as exc:
                lines.append(f"{index}. {job.name} — failed: {' '.join(str(exc).split())}")
                continue
            if result.ok:
                succeeded += 1
                detail = (
                    f"job {result.dsub_job_id}"
                    if result.dsub_job_id
                    else ' '.join(result.message.split())
                )
                lines.append(f"{index}. {job.name} — submitted ({detail})")
            else:
                lines.append(
                    f"{index}. {job.name} — failed: {' '.join(result.message.split())}"
                )
        summary = f"Submitted {succeeded} of {len(self._import_jobs)} jobs"
        results = self.query_one("#import_results", Static)
        results.update("\n".join([summary, *lines]))
        results.display = True
        self._set_import_status(summary, 0)
        self._refresh_quota()
        severity = "information" if succeeded == len(self._import_jobs) else "warning"
        self.notify(summary, severity=severity)

    def _commit_job_editor(self) -> bool:
        self._refresh_validation()
        if self.query_one("#btn_preview", Button).disabled:
            try:
                entity = self._read_editor()
            except ValueError as exc:
                self.notify(str(exc), severity="warning")
            else:
                self._validate_entity(entity)
            return False
        if self._selected is not None and not self._adding_new_entity:
            return self._commit_selected_editor()
        try:
            entity = self._read_editor()
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return False
        if not self._entity_has_input(entity):
            return bool(self.job.entities)
        if not self._validate_entity(entity):
            return False
        self.job.entities.append(entity)
        self._selected = len(self.job.entities) - 1
        self._adding_new_entity = False
        self._append_list_item()
        self.query_one("#entity_list", ListView).index = self._selected
        self._refresh_validation()
        return True

    def _save_draft(self) -> None:
        if self._draft_save_timer is not None:
            self._draft_save_timer.stop()
            self._draft_save_timer = None
        if not self._commit_job_editor():
            return
        try:
            root = Path(self.job.jobs_root).expanduser() if self.job.jobs_root else None
            job_dir = JobStore(root=root).save_draft(self.job)
        except Exception as exc:
            self.notify(f"Save failed: {exc}", severity="error")
            return
        self.notify(f"Saved draft: {job_dir.name}")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        idx = event.list_view.index
        if idx is None:
            return
        if self._selected is not None and not self._commit_selected_editor():
            event.list_view.index = self._selected
            return
        self._set_more_menu_visible(False)
        self._selected = idx
        self._load_editor(idx)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn_add_entity":
            if not self._editor_open:
                self.action_add_protein()
                return
            if self._selected is None or self._adding_new_entity:
                if not self._add_from_editor():
                    return
            elif not self._commit_selected_editor():
                return
            self._adding_new_entity = True
            self.query_one("#ent_type", Select).value = EntityType.PROTEIN
            self._reset_editor()
            self._schedule_draft_save()
        elif bid == "btn_job_chemistry":
            if self.job.entities and not self._commit_job_editor():
                return
            self._set_more_menu_visible(False)
            from af3_tui.screens.field_options import JobChemistryScreen
            self.app.push_screen(JobChemistryScreen(self.job), self._on_entity_options_closed)
        elif bid in ("btn_entity_details", "btn_ligand_definition"):
            if self._selected is not None and not self._adding_new_entity:
                try:
                    self.job.entities[self._selected] = self._read_editor()
                except ValueError as exc:
                    self.notify(str(exc), severity="warning")
                    return
            elif not self._commit_job_editor():
                return
            if self._selected is None:
                return
            self._set_more_menu_visible(False)
            from af3_tui.screens.field_options import EntityDetailsScreen
            entity = self.job.entities[self._selected]
            if bid == "btn_ligand_definition" and entity.entity_type not in (EntityType.LIGAND, EntityType.CCD_CODE):
                return
            section = "ligand" if bid == "btn_ligand_definition" else "identity"
            self.app.push_screen(EntityDetailsScreen(entity, self.job, section=section), self._on_entity_options_closed)
        elif bid == "btn_clear_options":
            self._clear_current_options()
        elif bid == "btn_move_up":
            self._set_more_menu_visible(False)
            self.action_move_entity_up()
        elif bid == "btn_move_down":
            self._set_more_menu_visible(False)
            self.action_move_entity_down()
        elif bid == "btn_delete":
            self._set_more_menu_visible(False)
            self.action_delete_current()
        elif bid == "btn_more":
            visible = self.query_one("#more_menu").styles.visibility != "visible"
            self._set_more_menu_visible(visible)
            if visible:
                self._update_more_options()
                self._position_more_menu()
        elif bid == "btn_close_options":
            self._set_more_menu_visible(False)
            self.query_one("#btn_more", Button).focus()
        elif bid in ("btn_ptms", "btn_custom_msa", "btn_template_settings"):
            if not self._commit_job_editor() or self._selected is None:
                return
            entity = self.job.entities[self._selected]
            if entity.entity_type != EntityType.PROTEIN and not (bid == "btn_custom_msa" and entity.entity_type == EntityType.RNA):
                return
            self._set_more_menu_visible(False)
            from af3_tui.screens.entity_options import (
                CustomMsaEditorScreen,
                PtmEditorScreen,
                TemplateSettingsScreen,
            )

            editors = {
                "btn_ptms": ("ptms", PtmEditorScreen),
                "btn_custom_msa": ("custom-msa", CustomMsaEditorScreen),
                "btn_template_settings": ("template-settings", TemplateSettingsScreen),
            }
            key, screen_cls = editors[bid]
            extra = {"job": self.job} if bid == "btn_template_settings" else {}
            self._open_entity_editor(key, screen_cls, entity, **extra)
        elif bid == "btn_modifications":
            if not self._commit_job_editor() or self._selected is None:
                return
            entity = self.job.entities[self._selected]
            if entity.entity_type not in (EntityType.DNA, EntityType.RNA):
                return
            self._set_more_menu_visible(False)
            from af3_tui.screens.entity_options import NucleicAcidModificationEditorScreen

            self._open_entity_editor("nucleic-modifications", NucleicAcidModificationEditorScreen, entity)
        elif bid == "btn_reverse_complement":
            self._set_more_menu_visible(False)
            self._reverse_complement_dna()
        elif bid == "btn_clear":
            self.action_clear_entities()
        elif bid == "btn_about_editor":
            help_text = self.query_one("#editor_help", Static)
            help_text.display = not help_text.display
            event.button.label = "Show less" if help_text.display else "Learn more"
        elif bid == "btn_import":
            self._open_import_form()
        elif bid == "btn_import_confirm":
            if self._parse_import():
                imported = list(self._import_jobs)
                self._finish_import(imported, False)

        elif bid == "btn_import_cancel":
            self._close_import_form()
        elif bid == "btn_save_draft":
            self._save_draft()
        elif bid == "btn_preview":
            self.action_preview()
        elif bid == "btn_history":
            self.action_history()
        elif bid == "btn_advanced":
            self.action_advanced()
        elif bid == "btn_quit":
            self.app.exit()

    def _clear_current_options(self) -> None:
        if self._selected is None or self._adding_new_entity:
            if self._editor_entity_type() in (EntityType.LIGAND, EntityType.CCD_CODE, EntityType.ION):
                self.query_one("#ent_ligand_mode", Select).value = "none"
                self.query_one("#ent_ccd", Select).clear()
                self.query_one("#ent_ion", Select).clear()
                self.query_one("#ent_smiles", Input).value = ""
                self.query_one("#ent_ccd_code", Input).value = ""
            self._refresh_validation()
            self._schedule_draft_save()
            return
        try:
            entity = self._read_editor()
            self.job.entities[self._selected] = entity
        except ValueError:
            entity = self.job.entities[self._selected]
        entity.description = None
        if entity.entity_type in (EntityType.LIGAND, EntityType.CCD_CODE, EntityType.ION):
            entity.ccd_code = ""
            entity.ccd_codes = []
            entity.smiles = ""
        ids = set(entity.ids)
        self.job.bonded_atom_pairs = [bond for bond in self.job.bonded_atom_pairs if not any(atom[0] in ids for atom in bond)]
        entity.unpaired_msa = None
        entity.paired_msa = None
        entity.unpaired_msa_path = None
        entity.paired_msa_path = None
        entity.templates = None
        entity.prepared_search_query = None
        entity.modifications.clear()
        self.job.flag_overrides.pop("max_template_date", None)
        self._load_editor(self._selected)
        self._save_current_draft_now()
        self.notify("Entity options cleared")

    def _set_more_menu_visible(self, visible: bool) -> None:
        """Toggle the overlay without triggering a full-screen layout pass."""
        self.query_one("#more_menu").styles.visibility = (
            "visible" if visible else "hidden"
        )

    def _position_more_menu(self) -> None:
        """Anchor the More menu under its button, flipping up when needed."""
        menu = self.query_one("#more_menu")
        button = self.query_one("#btn_more", Button)
        width = menu.outer_size.width or 28
        # Height is not laid out yet on the first frame; derive it from the
        # visible options (3 rows each: 1 content + 2 border) plus the border.
        visible_options = [child for child in menu.query(Button) if child.display]
        height = min(2 + 3 * len(visible_options), self.size.height)
        menu.styles.height = height
        x = min(button.region.x, max(0, self.size.width - width))
        below = button.region.bottom
        above = button.region.y - height
        if below + height <= self.size.height or above < 0:
            y = below
        else:
            y = above
        y = max(0, min(y, max(0, self.size.height - height)))
        menu.styles.offset = (x, y)

    def _open_entity_editor(
        self, key: str, screen_cls, entity: EntitySpec, **extra
    ) -> None:
        """Show a cached editor modal so reopening skips a full modal mount."""
        name = f"entity-editor-{key}"
        if self.app.is_screen_installed(name):
            screen = self.app.get_screen(name)
            # Rebind before making the cached modal visible, so fields from the
            # previously selected entity are never shown or saved for this one.
            screen.load_entity(entity, **extra)
            self.app.push_screen(name, self._on_entity_options_closed)
        else:
            self.app.install_screen(screen_cls(entity), name)
            screen = self.app.get_screen(name)
            self.app.push_screen(name, self._on_entity_options_closed)
            if extra:
                self.app.call_after_refresh(
                    partial(screen.load_entity, entity, **extra)
                )

    def _on_entity_options_closed(self, saved: bool | None) -> None:
        if saved:
            if self._selected is not None and self._selected < len(self.job.entities):
                self._load_editor(self._selected)
                self._update_list_item(self._selected)
            self._save_current_draft_now()

    def _reverse_complement_dna(self) -> None:
        if self.query_one("#ent_type", Select).value != EntityType.DNA:
            return
        sequence = self._editor_sequence().upper()
        if not sequence:
            self.notify("Enter a DNA sequence first", severity="warning")
            return
        invalid_bases = set(sequence) - set("ACGT")
        if invalid_bases:
            self.notify(
                f"Unsupported DNA bases: {', '.join(sorted(invalid_bases))}",
                severity="warning",
            )
            return

        if self._selected is None or self._adding_new_entity:
            if not self._add_from_editor():
                return
        elif not self._commit_selected_editor():
            return

        forward = self.job.entities[self._selected]
        reverse_complement = sequence.translate(str.maketrans("ACGT", "TGCA"))[::-1]
        self.job.entities.append(
            EntitySpec(
                entity_type=EntityType.DNA,
                sequence=reverse_complement,
                copies=forward.copies,
            )
        )
        self._selected = len(self.job.entities) - 1
        self._adding_new_entity = False
        self._append_list_item()
        self._load_editor(self._selected)
        self.notify("Added the reverse complement as a new DNA entity")

    def _add_blank(self, et: EntityType) -> None:
        if et == EntityType.ION:
            ent = EntitySpec(entity_type=et, ccd_code="MG", copies=1)
        elif et == EntityType.LIGAND:
            ent = EntitySpec(entity_type=et, ccd_code="ATP", copies=1)
        elif et == EntityType.CCD_CODE:
            ent = EntitySpec(entity_type=et, ccd_code="", copies=1)
        else:
            ent = EntitySpec(entity_type=et, sequence="", copies=1)
        self.job.entities.append(ent)
        self._selected = len(self.job.entities) - 1
        self._adding_new_entity = False
        self._append_list_item()
        self._load_editor(self._selected)
        self.notify(f"Added {et.value}")

    def action_delete_current(self) -> None:
        if self._selected is None:
            self.notify(tr("Select an entity first"), severity="warning")
            return
        self._remove_selected()

    def action_move_entity_up(self) -> None:
        self._move_selected(-1)

    def action_move_entity_down(self) -> None:
        self._move_selected(1)

    def _move_selected(self, delta: int) -> None:
        if self._selected is None or not 0 <= self._selected < len(self.job.entities):
            self.notify(tr("Select an entity first"), severity="warning")
            return
        target = self._selected + delta
        if target < 0 or target >= len(self.job.entities):
            return
        if not self._commit_selected_editor():
            return
        source = self._selected
        entities = self.job.entities
        entities[source], entities[target] = entities[target], entities[source]
        self._selected = target
        self._update_list_item(source)
        self._update_list_item(target)
        self.query_one("#entity_list", ListView).index = target
        self._load_editor(target)
        self._save_current_draft_now()
        self.notify("Entity order updated")

    def _remove_selected(self) -> None:
        if self._selected is None:
            self.notify("Select an entity first", severity="warning")
            return
        removed_index = self._selected
        removed_ids = set(self.job.entities[removed_index].ids)
        self.job.bonded_atom_pairs = [bond for bond in self.job.bonded_atom_pairs if not any(atom[0] in removed_ids for atom in bond)]
        del self.job.entities[removed_index]
        self._adding_new_entity = False
        self._selected = min(removed_index, len(self.job.entities) - 1) if self.job.entities else None
        self._editor_open = self._selected is not None
        self._refresh_list()
        if self._selected is not None:
            self._load_editor(self._selected)
        else:
            self._reset_editor()
        self._save_current_draft_now()

    def _save_current_draft_now(self) -> None:
        if self._draft_save_timer is not None:
            self._draft_save_timer.stop()
        if not self._persist_current_draft():
            self.notify("Could not update current draft.", severity="warning")

    def _commit_selected_editor(self) -> bool:
        if self._selected is None:
            return True
        if self._adding_new_entity:
            try:
                entity = self._read_editor()
            except Exception as exc:
                self.notify(str(exc), severity="error")
                return False
            if not self._entity_has_input(entity):
                return True
            return self._add_from_editor()
        try:
            entity = self._read_editor()
        except Exception as exc:
            self.notify(str(exc), severity="error")
            return False
        if not self._validate_entity(entity):
            return False
        self.job.entities[self._selected] = entity
        self._update_list_item(self._selected)
        return True

    @staticmethod
    def _entity_has_input(entity: EntitySpec) -> bool:
        if entity.entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA):
            return bool(entity.sequence)
        if entity.entity_type == EntityType.LIGAND:
            return bool(entity.ccd_code or entity.smiles)
        return bool(entity.ccd_code)

    def _validate_entity(self, entity: EntitySpec) -> bool:
        if entity.entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA):
            if not entity.sequence:
                self.notify("Enter a sequence before adding the entity", severity="warning")
                return False
            message = sequence_error(entity.entity_type, entity.sequence)
            if message:
                self.notify(message, severity="error")
                return False
        elif entity.entity_type == EntityType.LIGAND:
            if not entity.ccd_code and not entity.smiles:
                self.notify("Enter a ligand CCD code or SMILES", severity="warning")
                return False
        elif entity.entity_type == EntityType.CCD_CODE:
            if not entity.ccd_code:
                self.notify("Enter a CCD code", severity="warning")
                return False
            if not entity.component_codes:
                self.notify(tr("CCD code not found in the local dictionary."), severity="error")
                return False
        elif entity.entity_type == EntityType.ION and not entity.ccd_code:
            self.notify("Enter an ion CCD code", severity="warning")
            return False
        message = copies_error(entity.copies, entity.entity_type)
        if message:
            self.notify(message, severity="error")
            return False
        return True

    def _reset_editor(self) -> None:
        self.query_one("#ent_ligand_mode", Select).value = "none"
        self.query_one("#ent_copies", Input).value = "1"
        self.query_one("#ent_sequence", TextArea).text = ""
        self.query_one("#ent_smiles", Input).value = ""
        self.query_one("#ent_ccd_code", Input).value = ""
        self.query_one("#ent_ccd", Select).clear()
        self.query_one("#ent_ion", Select).clear()
        self._set_more_menu_visible(False)
        self._update_editor_fields()
        self._update_more_options()
        self._refresh_validation()

    def _add_from_editor(self) -> bool:
        try:
            ent = self._read_editor()
        except Exception as exc:
            self.notify(str(exc), severity="error")
            return False
        if not self._validate_entity(ent):
            return False
        self.job.entities.append(ent)
        self._selected = len(self.job.entities) - 1
        self._adding_new_entity = True
        self._append_list_item()
        self._reset_editor()
        self.notify("Entity added")
        return True

    def action_add_protein(self) -> None:
        if self._selected is not None and not self._commit_selected_editor():
            return
        self._selected = None
        self._adding_new_entity = False
        self._editor_open = True
        self.query_one("#ent_type", Select).value = EntityType.PROTEIN
        self._refresh_list()
        self._reset_editor()

    def action_clear_entities(self) -> None:
        if self._draft_save_timer is not None:
            self._draft_save_timer.stop()
            self._draft_save_timer = None
        self.job.entities.clear()
        self.job.bonded_atom_pairs.clear()
        self._selected = None
        self._adding_new_entity = False
        self._editor_open = True
        self._refresh_list()
        self.query_one("#ent_type", Select).value = EntityType.PROTEIN
        self._reset_editor()
        self._refresh_validation()
        try:
            root = Path(self.job.jobs_root).expanduser() if self.job.jobs_root else None
            JobStore(root=root).clear_current_draft()
        except OSError as exc:
            self.notify(f"Could not clear saved draft: {exc}", severity="warning")
        self.notify("Cleared entities")

    def action_preview(self) -> None:
        try:
            entity = self._read_editor()
        except ValueError as exc:
            self.notify(str(exc), severity="warning")
            return

        spec = self.job.model_copy(deep=True)
        editing_existing = self._selected is not None and not self._adding_new_entity
        if editing_existing or self._entity_has_input(entity):
            if not self._validate_entity(entity):
                return
            if editing_existing:
                spec.entities[self._selected] = entity
            else:
                spec.entities.append(entity)
        if not spec.entities:
            return

        spec.discard_stale_search_results()
        model_seeds = spec.model_seeds
        try:
            build_af3_dict(spec)
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return
        finally:
            spec.model_seeds = model_seeds
        from af3_tui.screens.preview import PreviewScreen

        self.app.push_screen(PreviewScreen(spec, on_queue_saved=self._remember_queue))

    def _remember_queue(self, queue: str) -> None:
        self.job.dsub.queue = queue

    def action_history(self) -> None:
        if not self._commit_selected_editor():
            return
        from af3_tui.screens.history import HistoryScreen

        self.app.push_screen(HistoryScreen(self.job))

    def action_advanced(self) -> None:
        if not self._commit_selected_editor():
            return
        from af3_tui.screens.advanced import AdvancedScreen

        self.app.push_screen(AdvancedScreen(self.job))
