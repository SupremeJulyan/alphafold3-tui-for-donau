"""Compose editors for chain identity, ligand components and job chemistry."""
import re

from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Label, ListItem, ListView, Select, Static, TextArea

from af3_tui.backend.chemistry import ensure_ids, read_input_text, validate_chemistry
from af3_tui.backend.models import EntitySpec, EntityType
from af3_tui.i18n import tr
from af3_tui.path_input import PathAutocompleteInput

CSS = """
ModalScreen { align: center middle; }
#fields_dialog { width: 90%; max-width: 100; height: auto; max-height: 90%; border: solid $primary; background: $surface; padding: 1 2; }
#fields_dialog Label, #fields_help { height: auto; }
#fields_dialog TextArea { height: 8; }
#fields_dialog Horizontal { height: auto; }
#fields_dialog Horizontal Input, #fields_dialog Horizontal Select { width: 1fr; }
#fields_dialog Horizontal Button { width: auto; }
#bond_list { height: 6; }
"""


class EntityDetailsScreen(ModalScreen[bool]):
    CSS = CSS

    def __init__(self, entity, job, *, section="identity"):
        super().__init__()
        self.entity, self.job = entity, job
        self.section = section
        ensure_ids(job)

    def compose(self) -> ComposeResult:
        ligand = self.entity.entity_type in (EntityType.LIGAND, EntityType.CCD_CODE, EntityType.ION)
        with VerticalScroll(id='fields_dialog'):
            yield Label(tr('Ligand definition' if self.section == 'ligand' else 'Chain identity and description'))
            if self.section == 'identity':
                yield Label(tr('Chain IDs (one per copy, comma-separated)'))
                yield Input(','.join(self.entity.ids), id='field_ids')
                yield Label(tr('Description (BH only)'))
                yield Input(self.entity.description or '', id='field_description')
                if self.job.af3_version == 'hw':
                    yield Static(tr('AF3 version is a job setting; BH descriptions require BH.'), id='identity_version_help')
            if ligand and self.section == "ligand":
                yield Label(tr('Ligand definition'))
                yield Select([(tr('None'), 'none'), (tr('CCD components'), 'ccd'), ('SMILES', 'smiles')],
                             value='smiles' if self.entity.smiles else 'ccd' if self.entity.component_codes else 'none', allow_blank=False, id='field_ligand_mode')
                yield Label(tr('CCD component IDs in residue order'), id='field_codes_label')
                yield Input(','.join(self.entity.component_codes), id='field_codes')
                yield Label('SMILES', id='field_smiles_label')
                yield Input(self.entity.smiles, id='field_smiles')
            if self.section == 'identity':
                yield Static(tr('Renaming a chain updates its covalent bond references.'), id='fields_help')
            with Horizontal():
                yield Button(tr('Discard'), id='field_cancel')
                yield Button(tr('Save changes'), id='field_save')

    def on_mount(self):
        self._apply_ligand_mode()

    def on_select_changed(self, event):
        if event.select.id == 'field_ligand_mode':
            self._apply_ligand_mode()

    def _apply_ligand_mode(self):
        if not self.query('#field_ligand_mode'):
            return
        mode = self.query_one('#field_ligand_mode', Select).value
        smiles = mode == 'smiles'
        ccd = mode == 'ccd'
        for selector in ('#field_codes_label', '#field_codes'):
            self.query_one(selector).display = ccd
        for selector in ('#field_smiles_label', '#field_smiles'):
            self.query_one(selector).display = smiles
        self.query_one('#field_codes', Input).disabled = not ccd
        self.query_one('#field_smiles', Input).disabled = not smiles

    def on_button_pressed(self, event):
        if event.button.id == 'field_cancel':
            self.dismiss(False)
        elif event.button.id == 'field_save':
            try:
                values = self.entity.model_dump()
                if self.section == 'identity':
                    values['ids'] = [value.strip() for value in self.query_one('#field_ids', Input).value.split(',') if value.strip()]
                    if len(values['ids']) != self.entity.copies:
                        raise ValueError(tr('Chain ID count must match copies'))
                    values['description'] = self.query_one('#field_description', Input).value.strip() or None
                if self.query('#field_codes'):
                    mode = self.query_one('#field_ligand_mode', Select).value
                    codes = re.split(r'[,\s]+', self.query_one('#field_codes', Input).value.strip()) if mode == 'ccd' else []
                    values['ccd_codes'] = codes
                    values['ccd_code'] = codes[0] if codes else ''
                    values['smiles'] = self.query_one('#field_smiles', Input).value.strip() if mode == 'smiles' else ''
                    if values['smiles'] or len(codes) > 1:
                        values['entity_type'] = EntityType.LIGAND
                    if mode != 'none' and not (values['smiles'] or codes):
                        raise ValueError(tr('Enter a ligand CCD code or SMILES'))
                replacement = EntitySpec.model_validate(values)
                candidate = self.job.model_copy(deep=True)
                index = next(i for i, entity in enumerate(self.job.entities) if entity is self.entity)
                candidate.entities[index] = replacement
                renames = dict(zip(self.entity.ids, replacement.ids))
                candidate.bonded_atom_pairs = [tuple((renames.get(chain, chain), pos, atom) for chain, pos, atom in bond)
                                               for bond in candidate.bonded_atom_pairs]
                if self.section == 'ligand' and mode == 'none':
                    ids = set(replacement.ids)
                    candidate.bonded_atom_pairs = [bond for bond in candidate.bonded_atom_pairs if not any(atom[0] in ids for atom in bond)]
                validate_chemistry(candidate)
            except (ValueError, OSError) as exc:
                self.notify(str(exc), severity='error')
                return
            self.job.entities[index] = replacement
            self.job.af3_version = candidate.af3_version
            self.job.bonded_atom_pairs = candidate.bonded_atom_pairs
            self.dismiss(True)


class JobChemistryScreen(ModalScreen[bool]):
    CSS = CSS

    def __init__(self, job):
        super().__init__()
        self.job = job
        ensure_ids(job)
        self.bonds = list(job.bonded_atom_pairs)

    def compose(self) -> ComposeResult:
        ids = [(value, value) for entity in self.job.entities for value in entity.ids]
        with VerticalScroll(id='fields_dialog'):
            yield Label(tr('Chemistry settings'))
            yield Label(tr('AF3 version (whole job)'))
            yield Select([('HW', 'hw'), ('BH', 'bh')], value=self.job.af3_version, allow_blank=False, id='chemistry_version')
            yield Static(tr('Residue positions start at 1. Atom names must match the CCD. Built-in CCD atom names are checked by the AF3 backend.'), id='fields_help')
            for side in ('a', 'b'):
                with Horizontal():
                    yield Select(ids, prompt=tr('None'), id='bond_' + side + '_chain')
                    yield Input(placeholder=tr('Residue (1-based)'), type='integer', id='bond_' + side + '_residue')
                    yield Input(placeholder=tr('Atom name'), id='bond_' + side + '_atom')
            with Horizontal():
                yield Button(tr('Add bond'), id='bond_add')
                yield Button(tr('Remove selected bond'), id='bond_remove')
            yield ListView(id='bond_list')
            yield Label(tr('Custom CCD source'))
            yield Select([(tr('None'), 'none'), (tr('CIF text'), 'text'), (tr('CIF file'), 'file')],
                         value='file' if self.job.user_ccd_path else 'text' if self.job.user_ccd else 'none',
                         allow_blank=False, id='ccd_mode')
            yield PathAutocompleteInput(value=self.job.user_ccd_path or '', placeholder='/path/to/custom.cif', id='user_ccd_path')
            yield TextArea(self.job.user_ccd or '', id='user_ccd_text')
            with Horizontal():
                yield Button(tr('Reset'), id='chemistry_reset')
                yield Button(tr('Discard'), id='chemistry_cancel')
                yield Button(tr('Save changes'), id='chemistry_save')

    def on_mount(self):
        self._refresh_bonds()
        self._apply_ccd_mode()

    def on_select_changed(self, event):
        if event.select.id == 'ccd_mode':
            self._apply_ccd_mode()

    def _apply_ccd_mode(self):
        mode = self.query_one('#ccd_mode', Select).value
        for selector, active in (('#user_ccd_path', mode == 'file'), ('#user_ccd_text', mode == 'text')):
            widget = self.query_one(selector)
            widget.display = active
            widget.disabled = not active

    def _refresh_bonds(self):
        view = self.query_one('#bond_list', ListView)
        view.clear()
        for bond in self.bonds:
            view.append(ListItem(Label(' — '.join(f'{chain}:{residue}:{atom}' for chain, residue, atom in bond))))

    def _candidate(self, bonds):
        candidate = self.job.model_copy(deep=True)
        candidate.af3_version = self.query_one("#chemistry_version", Select).value
        mode = self.query_one('#ccd_mode', Select).value
        candidate.user_ccd = self.query_one('#user_ccd_text', TextArea).text if mode == 'text' else None
        path = self.query_one('#user_ccd_path', PathAutocompleteInput).value.strip()
        if mode == 'file' and not path:
            raise ValueError(tr('Select a CCD file'))
        candidate.user_ccd_path = path if mode == 'file' else None
        candidate.bonded_atom_pairs = bonds
        candidate = type(candidate).model_validate(candidate.model_dump())
        text = validate_chemistry(candidate)
        # Embed files so the saved job survives path changes and HW can read it.
        candidate.user_ccd, candidate.user_ccd_path = text, None
        return candidate

    def on_button_pressed(self, event):
        bid = event.button.id
        if bid == 'chemistry_reset':
            self.bonds = []
            self._refresh_bonds()
            self.query_one('#ccd_mode', Select).value = 'none'
            self.query_one('#user_ccd_path', PathAutocompleteInput).value = ''
            self.query_one('#user_ccd_text', TextArea).load_text('')
            for side in ('a', 'b'):
                self.query_one('#bond_' + side + '_chain', Select).clear()
                self.query_one('#bond_' + side + '_residue', Input).value = ''
                self.query_one('#bond_' + side + '_atom', Input).value = ''
            return
        if bid == 'chemistry_cancel':
            self.dismiss(False)
            return
        if bid == 'bond_remove':
            index = self.query_one('#bond_list', ListView).index
            if index is not None and index < len(self.bonds):
                del self.bonds[index]
                self._refresh_bonds()
            return
        try:
            if bid == 'bond_add':
                atoms = []
                for side in ('a', 'b'):
                    chain = self.query_one('#bond_' + side + '_chain', Select).value
                    residue = int(self.query_one('#bond_' + side + '_residue', Input).value)
                    atom = self.query_one('#bond_' + side + '_atom', Input).value.strip()
                    if not isinstance(chain, str):
                        raise ValueError(tr('Select a chain'))
                    atoms.append((chain, residue, atom))
                bonds = self.bonds + [tuple(atoms)]
                self._candidate(bonds)
                self.bonds = bonds
                self._refresh_bonds()
            elif bid == 'chemistry_save':
                candidate = self._candidate(self.bonds)
                self.job.bonded_atom_pairs = candidate.bonded_atom_pairs
                self.job.user_ccd = candidate.user_ccd
                self.job.user_ccd_path = None
                self.job.af3_version = candidate.af3_version
                self.dismiss(True)
        except (ValueError, OSError) as exc:
            self.notify(str(exc), severity='error')
