"""Entity composition screen (AlphaFold Server-like)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import Screen
from textual.widgets import (
    Button,
    Footer,
    Header,
    Input,
    Label,
    ListItem,
    ListView,
    Select,
    Static,
    TextArea,
)

from af3_tui.backend.config import load_defaults
from af3_tui.backend.json_builder import build_af3_dict, import_any_json, parse_fasta
from af3_tui.path_input import PathAutocompleteInput
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.store import JobStore


class ComposeScreen(Screen):
    BINDINGS = [
        Binding("a", "add_protein", "Add protein"),
        Binding("p", "preview", "Preview"),
        Binding("h", "history", "History"),
        Binding("v", "advanced", "Advanced"),
        Binding("c", "clear_entities", "Clear"),
        Binding("q", "app.quit", "Quit"),
    ]

    CSS = """
    ComposeScreen { layout: vertical; }
    #title { text-style: bold; padding: 1 2; }
    #main { height: 1fr; padding: 0 2; }
    #hint { height: auto; border: round $primary; padding: 1 2; margin-bottom: 1; color: $text-muted; }
    #top_actions { height: auto; align-horizontal: left; }
    #import_form { height: auto; }
    #import_path { width: 1fr; }
    #entity_list { height: auto; max-height: 8; width: 1fr; border: round $primary; }
    #empty_entities { color: $text-muted; padding: 1 2; }
    #entity_add { height: auto; align-horizontal: right; }
    #editor_actions { height: auto; }
    #more_menu { width: 28; height: auto; align-horizontal: right; }
    #more_menu Button { width: 1fr; }
    #editor { height: auto; width: 1fr; border: round $accent; padding: 1; margin-top: 1; }
    #entity_fields { height: auto; }
    #type_field, #copies_field, #sequence_field { height: auto; }
    #type_field, #copies_field { width: 1fr; }
    #sequence_field { width: 3fr; }
    #ent_type, #ent_copies, #ent_sequence { width: 1fr; }
    #ent_sequence { height: 3; }

    .row { height: auto; margin-bottom: 1; }
    """

    def __init__(self, job: JobSpec) -> None:
        super().__init__()
        self.job = job
        self._selected: Optional[int] = None
        self._adding_new_entity = False

    def compose(self) -> ComposeResult:
        defaults = load_defaults()
        ligands = defaults.get("ligand_ccd_choices") or ["ATP"]
        ions = defaults.get("ion_choices") or ["MG"]

        yield Header()
        yield Static("AlphaFold Server · Server — Donau job composer", id="title")
        with VerticalScroll(id="main"):
            yield Static(
                "AlphaFold Server allows you to model a structure consisting of many biological molecules.",
                id="hint",
            )
            with Horizontal(id="top_actions", classes="row"):
                yield Button("Upload JSON", id="btn_import")
                yield Button("Clear", id="btn_clear")
            with Horizontal(id="import_form", classes="row"):
                yield PathAutocompleteInput(id="import_path", placeholder="/path/to/job.json")
                yield Button("Confirm", id="btn_import_confirm", variant="primary")
                yield Button("Cancel", id="btn_import_cancel")
            yield Static("Entities")
            yield Static("No entities yet. Add one below to get started.", id="empty_entities")
            yield ListView(id="entity_list")
            with Vertical(id="editor"):
                with Horizontal(id="entity_fields"):
                    with Vertical(id="type_field"):
                        yield Label("Type")
                        yield Select(
                            [
                                ("Protein", EntityType.PROTEIN),
                                ("DNA", EntityType.DNA),
                                ("RNA", EntityType.RNA),
                                ("Ligand", EntityType.LIGAND),
                                ("CCD Code", EntityType.CCD_CODE),
                                ("Ion", EntityType.ION),
                            ],
                            value=EntityType.PROTEIN,
                            id="ent_type",
                        )
                    with Vertical(id="copies_field"):
                        yield Label("Copies")
                        yield Input(value="1", id="ent_copies", type="integer")
                    with Vertical(id="sequence_field"):
                        yield Label("Sequence / FASTA paste", id="sequence_label")
                        yield TextArea(id="ent_sequence")
                        yield Label("Ligand CCD", id="ligand_ccd_label")
                        yield Select(
                            [(c, c) for c in ligands],
                            id="ent_ccd",
                            allow_blank=True,
                        )
                        yield Label("Or SMILES (ligand)", id="smiles_label")
                        yield Input(id="ent_smiles", placeholder="optional SMILES")
                        yield Label("CCD Code", id="ccd_code_label")
                        yield Input(id="ent_ccd_code", placeholder="e.g. ATP")
                        yield Label("Ion CCD", id="ion_label")
                        yield Select(
                            [(c, c) for c in ions],
                            id="ent_ion",
                            allow_blank=True,
                        )
            with Vertical(id="editor_actions"):
                with Horizontal(id="entity_add", classes="row"):
                    yield Button("Add entity", id="btn_add_entity", variant="primary")
                    yield Button("More", id="btn_more")
                    yield Button("Remove", id="btn_remove", variant="error")
                with Vertical(id="more_menu"):
                    yield Button("PTMs", id="btn_ptms")
                    yield Button("Custom MSA", id="btn_custom_msa")
                    yield Button("Template settings", id="btn_template_settings")
                    yield Button("Modifications", id="btn_modifications")
                    yield Button("Reverse Complement", id="btn_reverse_complement")
                    yield Button("Delete", id="btn_delete", variant="error")
            with Horizontal(classes="row"):
                yield Button("Save job", id="btn_save_draft")
                yield Button("Advanced", id="btn_advanced")
                yield Button("History", id="btn_history")
                yield Button("Preview & submit", id="btn_preview", variant="success")

        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#import_form").display = False
        self.query_one("#more_menu").display = False
        self._refresh_list()
        self._update_editor_fields()


    def _refresh_list(self) -> None:
        lv = self.query_one("#entity_list", ListView)
        lv.clear()
        for i, ent in enumerate(self.job.entities):
            lv.append(ListItem(Label(f"[{i}] {ent.label()}")))
        if self._selected is not None and self._selected >= len(self.job.entities):
            self._selected = None
        self.query_one("#empty_entities", Static).display = not self.job.entities
        has_selection = self._selected is not None
        self.query_one("#editor").display = True
        self.query_one("#editor_actions").display = True
        self.query_one("#btn_remove", Button).disabled = not has_selection
        self.query_one("#entity_list", ListView).display = bool(self.job.entities)
        self._update_more_options()

    def _load_editor(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.job.entities):
            return
        ent = self.job.entities[idx]
        self._adding_new_entity = False
        self.query_one("#editor").display = True
        self.query_one("#editor_actions").display = True
        self.query_one("#btn_remove", Button).disabled = False
        self.query_one("#ent_type", Select).value = ent.entity_type
        self.query_one("#ent_copies", Input).value = str(ent.copies)
        self.query_one("#ent_sequence", TextArea).text = ent.sequence
        self.query_one("#ent_smiles", Input).value = ent.smiles
        self.query_one("#ent_ccd_code", Input).value = ent.ccd_code
        ccd_sel = self.query_one("#ent_ccd", Select)
        ion_sel = self.query_one("#ent_ion", Select)
        if ent.entity_type == EntityType.LIGAND and ent.ccd_code:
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

    def _existing_entity_options(self, entity_type: EntityType) -> Dict[str, Any]:
        if (
            self._adding_new_entity
            or self._selected is None
            or self._selected >= len(self.job.entities)
        ):
            return {}
        current = self.job.entities[self._selected]
        if current.entity_type != entity_type:
            return {}
        return {
            "unpaired_msa": current.unpaired_msa,
            "paired_msa": current.paired_msa,
            "modifications": current.modifications,
            "templates": current.templates,
        }

    def _read_editor(self) -> EntitySpec:
        et = self.query_one("#ent_type", Select).value
        if et is Select.BLANK or et is None:
            et = EntityType.PROTEIN
        copies_raw = self.query_one("#ent_copies", Input).value or "1"
        copies = max(1, int(copies_raw))
        seq = self.query_one("#ent_sequence", TextArea).text
        smiles = self.query_one("#ent_smiles", Input).value.strip()
        ccd_val = self.query_one("#ent_ccd", Select).value
        ion_val = self.query_one("#ent_ion", Select).value
        ccd_code = self.query_one("#ent_ccd_code", Input).value.strip()
        ccd = "" if ccd_val is Select.BLANK or ccd_val is None else str(ccd_val)
        ion = "" if ion_val is Select.BLANK or ion_val is None else str(ion_val)

        entity_type = EntityType(et) if not isinstance(et, EntityType) else et
        extra = self._existing_entity_options(entity_type)
        if entity_type == EntityType.ION:
            return EntitySpec(
                entity_type=entity_type, ccd_code=ion or ccd, copies=copies, **extra
            )
        if entity_type == EntityType.CCD_CODE:
            return EntitySpec(
                entity_type=entity_type, ccd_code=ccd_code, copies=copies, **extra
            )
        if entity_type == EntityType.LIGAND:
            return EntitySpec(
                entity_type=entity_type,
                ccd_code=ccd,
                smiles=smiles,
                copies=copies,
                **extra,
            )
        # polymer: strip FASTA header if single entry pasted
        entries = parse_fasta(seq)
        sequence = entries[0][1] if entries else ""
        return EntitySpec(
            entity_type=entity_type,
            sequence=sequence,
            copies=copies,
            **extra,
        )

    def _update_editor_fields(self) -> None:
        value = self.query_one("#ent_type", Select).value
        if value is Select.BLANK or value is None:
            entity_type = EntityType.PROTEIN
        else:
            entity_type = value if isinstance(value, EntityType) else EntityType(value)
        visible = {
            "sequence_label": entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA),
            "ent_sequence": entity_type in (EntityType.PROTEIN, EntityType.DNA, EntityType.RNA),
            "ligand_ccd_label": entity_type == EntityType.LIGAND,
            "ent_ccd": entity_type == EntityType.LIGAND,
            "smiles_label": entity_type == EntityType.LIGAND,
            "ent_smiles": entity_type == EntityType.LIGAND,
            "ccd_code_label": entity_type == EntityType.CCD_CODE,
            "ent_ccd_code": entity_type == EntityType.CCD_CODE,
            "ion_label": entity_type == EntityType.ION,
            "ent_ion": entity_type == EntityType.ION,
        }
        for widget_id, shown in visible.items():
            self.query_one(f"#{widget_id}").display = shown

    def on_select_changed(self, event: Select.Changed) -> None:
        if event.select.id == "ent_type":
            self._update_editor_fields()
            self._update_more_options()

    def _update_more_options(self) -> None:
        value = self.query_one("#ent_type", Select).value
        entity_type = (
            EntityType.PROTEIN
            if value is Select.BLANK or value is None
            else value if isinstance(value, EntityType) else EntityType(value)
        )
        selected = (
            self.job.entities[self._selected]
            if self._selected is not None and self._selected < len(self.job.entities)
            else None
        )
        selected_matches = selected is not None and selected.entity_type == entity_type
        editor_entries = parse_fasta(self.query_one("#ent_sequence", TextArea).text)
        editor_sequence = editor_entries[0][1] if editor_entries else ""
        sequence = selected.sequence if self._adding_new_entity and selected_matches else editor_sequence
        can_edit = selected_matches and bool(sequence)

        self.query_one("#btn_more", Button).disabled = False
        protein_option_ids = ("#btn_ptms", "#btn_custom_msa", "#btn_template_settings")
        for button_id in protein_option_ids:
            button = self.query_one(button_id, Button)
            button.display = entity_type == EntityType.PROTEIN
            button.disabled = not (entity_type == EntityType.PROTEIN and can_edit)

        nucleotide_type = entity_type in (EntityType.DNA, EntityType.RNA)
        modifications = self.query_one("#btn_modifications", Button)
        modifications.display = nucleotide_type
        modifications.disabled = not (nucleotide_type and can_edit)

        reverse_complement = self.query_one("#btn_reverse_complement", Button)
        reverse_complement.display = entity_type == EntityType.DNA
        reverse_complement.disabled = (
            entity_type != EntityType.DNA
            or not editor_sequence
            or not set(editor_sequence.upper()).issubset("ACGTRYMKBDHVN")
        )

        delete = self.query_one("#btn_delete", Button)
        delete.disabled = selected is None

    def on_text_area_changed(self, event: TextArea.Changed) -> None:
        if event.text_area.id == "ent_sequence":
            self._update_more_options()

    def _open_import_form(self) -> None:
        self.query_one("#import_form").display = True
        self.query_one("#import_path", Input).focus()

    def _close_import_form(self) -> None:
        self.query_one("#import_path", Input).value = ""
        self.query_one("#import_form").display = False
        self.query_one("#btn_import", Button).focus()

    def _import_json(self) -> bool:
        path_s = self.query_one("#import_path", Input).value.strip()
        if not path_s:
            self.notify("Provide a JSON path", severity="warning")
            return False
        try:
            imported = import_any_json(Path(path_s))
        except Exception as exc:
            self.notify(f"Import failed: {exc}", severity="error")
            return False
        self.job.name = imported.name
        self.job.entities = imported.entities
        self.job.model_seeds = list(imported.model_seeds)
        self.job.run_data_pipeline = imported.run_data_pipeline
        self.job.run_inference = imported.run_inference
        self.job.flag_overrides = dict(imported.flag_overrides)
        self.job.model_dir = imported.model_dir
        self.job.dsub = imported.dsub

        self._selected = 0 if imported.entities else None
        self._refresh_list()
        if self._selected is not None:
            self._load_editor(self._selected)
        self.notify(f"Imported {len(imported.entities)} entities from {Path(path_s).name}")
        return True

    def _save_draft(self) -> None:
        if not self._commit_selected_editor():
            return
        store = (
            JobStore(root=Path(self.job.jobs_root).expanduser())
            if self.job.jobs_root
            else JobStore()
        )
        try:
            job_dir = store.save_draft(self.job)
        except Exception as exc:
            self.notify(f"Save failed: {exc}", severity="error")
            return
        self.notify(f"Saved draft: {job_dir.name}")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        idx = event.list_view.index
        if idx is None:
            return
        self._selected = idx
        self._adding_new_entity = False
        self._load_editor(idx)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn_add_entity":
            if self._selected is None or self._adding_new_entity:
                self._add_from_editor()
                return
            if not self._commit_selected_editor():
                return
            self._adding_new_entity = True
            self._reset_editor()
        elif bid in ("btn_remove", "btn_delete"):
            self.query_one("#more_menu").display = False
            self._remove_selected()
        elif bid == "btn_more":
            menu = self.query_one("#more_menu")
            menu.display = not menu.display
        elif bid in ("btn_ptms", "btn_custom_msa", "btn_template_settings"):
            if not self._commit_selected_editor() or self._selected is None:
                return
            entity = self.job.entities[self._selected]
            if entity.entity_type != EntityType.PROTEIN:
                return
            self.query_one("#more_menu").display = False
            from af3_tui.screens.entity_options import (
                CustomMsaEditorScreen,
                PtmEditorScreen,
                TemplateSettingsScreen,
            )

            editors = {
                "btn_ptms": PtmEditorScreen,
                "btn_custom_msa": CustomMsaEditorScreen,
                "btn_template_settings": TemplateSettingsScreen,
            }
            self.app.push_screen(editors[bid](entity))
        elif bid == "btn_modifications":
            if not self._commit_selected_editor() or self._selected is None:
                return
            entity = self.job.entities[self._selected]
            if entity.entity_type not in (EntityType.DNA, EntityType.RNA):
                return
            self.query_one("#more_menu").display = False
            from af3_tui.screens.entity_options import NucleicAcidModificationEditorScreen

            self.app.push_screen(NucleicAcidModificationEditorScreen(entity))
        elif bid == "btn_reverse_complement":
            self._reverse_complement_dna()
        elif bid == "btn_clear":
            self.action_clear_entities()
        elif bid == "btn_import":
            self._open_import_form()
        elif bid == "btn_import_confirm":
            if self._import_json():
                self._close_import_form()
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

    def _reverse_complement_dna(self) -> None:
        if self.query_one("#ent_type", Select).value != EntityType.DNA:
            return
        sequence_input = self.query_one("#ent_sequence", TextArea)
        entries = parse_fasta(sequence_input.text)
        if not entries:
            self.notify("Enter a DNA sequence first", severity="warning")
            return

        sequence = entries[0][1].upper()
        complements = str.maketrans("ACGTRYMKBDHVN", "TGCAYRKMVHDBN")
        invalid_bases = set(sequence) - set("ACGTRYMKBDHVN")
        if invalid_bases:
            self.notify(
                f"Unsupported DNA bases: {', '.join(sorted(invalid_bases))}",
                severity="warning",
            )
            return

        reverse_complement = sequence.translate(complements)[::-1]
        header = (
            next(
                (line.strip() for line in sequence_input.text.splitlines() if line.strip().startswith(">")),
                None,
            )
            if sequence_input.text.lstrip().startswith(">")
            else None
        )
        sequence_input.text = f"{header}\n{reverse_complement}" if header else reverse_complement
        self.notify("DNA sequence reverse-complemented")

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
        self._refresh_list()
        self._load_editor(self._selected)
        self.notify(f"Added {et.value}")

    def _remove_selected(self) -> None:
        if self._selected is None:
            self.notify("Select an entity first", severity="warning")
            return
        removed_index = self._selected
        del self.job.entities[removed_index]
        self._adding_new_entity = False
        self._selected = min(removed_index, len(self.job.entities) - 1) if self.job.entities else None
        self._refresh_list()
        if self._selected is not None:
            self._load_editor(self._selected)
        else:
            self.query_one("#ent_type", Select).value = EntityType.PROTEIN
            self.query_one("#ent_copies", Input).value = "1"
            self.query_one("#ent_sequence", TextArea).text = ""
            self.query_one("#ent_smiles", Input).value = ""
            self.query_one("#ent_ccd_code", Input).value = ""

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
        self._refresh_list()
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
        elif entity.entity_type == EntityType.LIGAND:
            if not entity.ccd_code and not entity.smiles:
                self.notify("Enter a ligand CCD code or SMILES", severity="warning")
                return False
        elif entity.entity_type == EntityType.CCD_CODE and not entity.ccd_code:
            self.notify("Enter a CCD code", severity="warning")
            return False
        elif entity.entity_type == EntityType.ION and not entity.ccd_code:
            self.notify("Enter an ion CCD code", severity="warning")
            return False
        return True

    def _reset_editor(self) -> None:
        self.query_one("#ent_copies", Input).value = "1"
        self.query_one("#ent_sequence", TextArea).text = ""
        self.query_one("#ent_smiles", Input).value = ""
        self.query_one("#ent_ccd_code", Input).value = ""
        self.query_one("#ent_ccd", Select).clear()
        self.query_one("#ent_ion", Select).clear()
        self.query_one("#more_menu").display = False
        self._update_editor_fields()
        self._update_more_options()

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
        self._refresh_list()
        self._reset_editor()
        self.notify("Entity added")
        return True

    def action_add_protein(self) -> None:
        if self._selected is not None and not self._commit_selected_editor():
            return
        self._selected = None
        self._adding_new_entity = False
        self.query_one("#ent_type", Select).value = EntityType.PROTEIN
        self._refresh_list()
        self._reset_editor()

    def action_clear_entities(self) -> None:
        self.job.entities.clear()
        self._selected = None
        self._adding_new_entity = False
        self._refresh_list()
        self._reset_editor()
        self.notify("Cleared entities")

    def action_preview(self) -> None:
        if not self._commit_selected_editor():
            return
        model_seeds = self.job.model_seeds
        try:
            build_af3_dict(self.job)
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return
        finally:
            self.job.model_seeds = model_seeds
        from af3_tui.screens.preview import PreviewScreen

        self.app.push_screen(PreviewScreen(self.job))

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
