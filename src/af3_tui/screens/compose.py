"""Entity composition screen (AlphaFold Server-like)."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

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
from af3_tui.backend.json_builder import build_af3_dict, guess_polymer_type, import_any_json, parse_fasta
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
    #top_actions { height: auto; align-horizontal: right; }
    #entity_list { height: auto; max-height: 8; width: 1fr; border: round $primary; }
    #empty_entities { color: $text-muted; padding: 1 2; }
    #entity_add { height: auto; }
    #new_entity_type { width: 1fr; }
    #editor { height: auto; width: 1fr; border: round $accent; padding: 1; margin-top: 1; }
    #ent_sequence { height: 8; }
    #job_row { height: auto; }
    .row { height: auto; margin-bottom: 1; }
    """

    def __init__(self, job: JobSpec) -> None:
        super().__init__()
        self.job = job
        self._selected: Optional[int] = None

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
                yield Input(id="import_path", placeholder="/path/to/job.json")
                yield Button("Upload JSON", id="btn_import")
                yield Button("Clear", id="btn_clear")
            yield Static("Entities")
            yield Static("No entities yet. Add one below to get started.", id="empty_entities")
            yield ListView(id="entity_list")
            with Horizontal(id="entity_add", classes="row"):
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
                    id="new_entity_type",
                )
                yield Button("Add entity", id="btn_add_entity", variant="primary")
                yield Button("Remove", id="btn_remove", variant="error")
            with Vertical(id="editor"):
                yield Static("Entity editor", id="editor_title")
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
                yield Label("Copies")
                yield Input(value="1", id="ent_copies", type="integer")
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
                with Horizontal(classes="row"):
                    yield Button("Apply to selected", id="btn_apply", variant="success")
                    yield Button("Add from editor", id="btn_add_editor")
                    yield Button("Paste FASTA as entities", id="btn_fasta")
                with Horizontal(classes="row"):
                    yield Button("Move up", id="btn_move_up")
                    yield Button("Move down", id="btn_move_down")
            with Horizontal(classes="row"):
                yield Button("Save job", id="btn_save_draft")
                yield Button("Advanced", id="btn_advanced")
                yield Button("History", id="btn_history")
                yield Button("Preview & submit", id="btn_preview", variant="success")
            with Horizontal(id="job_row", classes="row"):
                yield Label("Job name:")
                yield Input(value=self.job.name, id="job_name", placeholder="job name")
        yield Footer()

    def on_mount(self) -> None:
        self._refresh_list()
        self._update_editor_fields()

    def _sync_name(self) -> None:
        name = self.query_one("#job_name", Input).value.strip()
        if name:
            self.job.name = name

    def _refresh_list(self) -> None:
        lv = self.query_one("#entity_list", ListView)
        lv.clear()
        for i, ent in enumerate(self.job.entities):
            lv.append(ListItem(Label(f"[{i}] {ent.label()}")))
        if self._selected is not None and self._selected >= len(self.job.entities):
            self._selected = None
        self.query_one("#empty_entities", Static).display = not self.job.entities
        self.query_one("#editor").display = self._selected is not None
        self.query_one("#entity_list", ListView).display = bool(self.job.entities)

    def _load_editor(self, idx: int) -> None:
        if idx < 0 or idx >= len(self.job.entities):
            return
        ent = self.job.entities[idx]
        self.query_one("#editor").display = True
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
        self.query_one("#editor_title", Static).update(f"Editing entity [{idx}]")
        self._update_editor_fields()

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
        if entity_type == EntityType.ION:
            return EntitySpec(entity_type=entity_type, ccd_code=ion or ccd, copies=copies)
        if entity_type == EntityType.CCD_CODE:
            return EntitySpec(entity_type=entity_type, ccd_code=ccd_code, copies=copies)
        if entity_type == EntityType.LIGAND:
            return EntitySpec(
                entity_type=entity_type,
                ccd_code=ccd,
                smiles=smiles,
                copies=copies,
            )
        # polymer: strip FASTA header if single entry pasted
        entries = parse_fasta(seq)
        sequence = entries[0][1] if entries else ""
        return EntitySpec(
            entity_type=entity_type,
            sequence=sequence,
            copies=copies,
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

    def _move_selected(self, offset: int) -> None:
        if self._selected is None:
            self.notify("Select an entity first", severity="warning")
            return
        if not self._commit_selected_editor():
            return
        target = self._selected + offset
        if target < 0 or target >= len(self.job.entities):
            return
        self.job.entities[self._selected], self.job.entities[target] = (
            self.job.entities[target],
            self.job.entities[self._selected],
        )
        self._selected = target
        self._refresh_list()
        self._load_editor(target)

    def _import_json(self) -> None:
        path_s = self.query_one("#import_path", Input).value.strip()
        if not path_s:
            self.notify("Provide a JSON path", severity="warning")
            return
        try:
            imported = import_any_json(Path(path_s))
        except Exception as exc:
            self.notify(f"Import failed: {exc}", severity="error")
            return
        self.job.name = imported.name
        self.job.entities = imported.entities
        self.job.model_seeds = list(imported.model_seeds)
        self.job.run_data_pipeline = imported.run_data_pipeline
        self.job.run_inference = imported.run_inference
        self.job.flag_overrides = dict(imported.flag_overrides)
        self.job.model_dir = imported.model_dir
        self.job.dsub = imported.dsub
        self.query_one("#job_name", Input).value = imported.name
        self._selected = None
        self._refresh_list()
        self.notify(f"Imported {len(imported.entities)} entities from {Path(path_s).name}")

    def _save_draft(self) -> None:
        if not self._commit_selected_editor():
            return
        self._sync_name()
        try:
            job_dir = JobStore().save_draft(self.job)
        except Exception as exc:
            self.notify(f"Save failed: {exc}", severity="error")
            return
        self.notify(f"Saved draft: {job_dir.name}")

    def on_list_view_selected(self, event: ListView.Selected) -> None:
        idx = event.list_view.index
        if idx is None:
            return
        self._selected = idx
        self._load_editor(idx)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        bid = event.button.id or ""
        if bid == "btn_add_entity":
            entity_type = self.query_one("#new_entity_type", Select).value
            if entity_type is not Select.BLANK and entity_type is not None:
                self._add_blank(EntityType(entity_type))
        elif bid == "btn_remove":
            self._remove_selected()
        elif bid == "btn_clear":
            self.action_clear_entities()
        elif bid == "btn_apply":
            self._apply_editor()
        elif bid == "btn_add_editor":
            self._add_from_editor()
        elif bid == "btn_fasta":
            self._add_fasta()
        elif bid == "btn_move_up":
            self._move_selected(-1)
        elif bid == "btn_move_down":
            self._move_selected(1)
        elif bid == "btn_import":
            self._import_json()
        elif bid == "btn_save_draft":
            self._save_draft()
        elif bid == "btn_preview":
            self.action_preview()
        elif bid == "btn_history":
            self.action_history()
        elif bid == "btn_advanced":
            self.action_advanced()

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
        self._refresh_list()
        self._load_editor(self._selected)
        self.notify(f"Added {et.value}")

    def _remove_selected(self) -> None:
        if self._selected is None:
            self.notify("Select an entity first", severity="warning")
            return
        del self.job.entities[self._selected]
        self._selected = None
        self._refresh_list()

    def _commit_selected_editor(self) -> bool:
        if self._selected is None:
            return True
        try:
            entity = self._read_editor()
        except Exception as exc:
            self.notify(str(exc), severity="error")
            return False
        self.job.entities[self._selected] = entity
        self._refresh_list()
        return True

    def _apply_editor(self) -> None:
        if self._selected is None:
            self.notify("Select an entity first", severity="warning")
            return
        if self._commit_selected_editor():
            self.notify("Entity updated")

    def _add_from_editor(self) -> None:
        try:
            ent = self._read_editor()
        except Exception as exc:
            self.notify(str(exc), severity="error")
            return
        self.job.entities.append(ent)
        self._selected = len(self.job.entities) - 1
        self._refresh_list()
        self.notify("Entity added")

    def _add_fasta(self) -> None:
        text = self.query_one("#ent_sequence", TextArea).text
        entries = parse_fasta(text)
        if not entries:
            self.notify("No FASTA / sequence found", severity="warning")
            return
        for _hdr, seq in entries:
            et = guess_polymer_type(seq)
            self.job.entities.append(
                EntitySpec(entity_type=et, sequence=seq, copies=1)
            )
        self._refresh_list()
        self.notify(f"Added {len(entries)} entities from FASTA")

    def action_add_protein(self) -> None:
        self._add_blank(EntityType.PROTEIN)

    def action_clear_entities(self) -> None:
        self.job.entities.clear()
        self._selected = None
        self._refresh_list()
        self.notify("Cleared entities")

    def action_preview(self) -> None:
        if not self._commit_selected_editor():
            return
        self._sync_name()
        try:
            build_af3_dict(self.job)
        except ValueError as exc:
            self.notify(str(exc), severity="error")
            return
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
        self._sync_name()
        from af3_tui.screens.advanced import AdvancedScreen

        self.app.push_screen(AdvancedScreen(self.job))
