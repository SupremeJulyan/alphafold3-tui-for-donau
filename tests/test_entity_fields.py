import asyncio
import gzip
import json

import pytest
from textual.app import App
from textual.widgets import Button, Input, RadioSet, Select, TextArea

from af3_tui.backend.chemistry import ensure_ids, validate_chemistry
from af3_tui.backend.json_builder import build_af3_dict, import_any_json, load_jobs_json
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec, TemplateSpec, chain_ids
from af3_tui.backend.store import JobStore
from af3_tui.screens.compose import ComposeScreen
from af3_tui.screens.entity_options import CustomMsaEditorScreen, _press_radio
from af3_tui.screens.field_options import EntityDetailsScreen, JobChemistryScreen


@pytest.fixture(autouse=True)
def restore_event_loop_policy():
    original = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
    try:
        yield
    finally:
        asyncio.set_event_loop_policy(original)


CCD = '''data_CUSTOM
_chem_comp.id CUSTOM
_chem_comp.name 'custom component'
_chem_comp.type non-polymer
_chem_comp.formula C2
_chem_comp.mon_nstd_parent_comp_id ?
_chem_comp.pdbx_synonyms ?
_chem_comp.formula_weight 24
loop_
_chem_comp_atom.comp_id
_chem_comp_atom.atom_id
_chem_comp_atom.type_symbol
_chem_comp_atom.charge
_chem_comp_atom.pdbx_model_Cartn_x_ideal
_chem_comp_atom.pdbx_model_Cartn_y_ideal
_chem_comp_atom.pdbx_model_Cartn_z_ideal
CUSTOM C1 C 0 0 0 0
CUSTOM C2 C 0 1 0 0
loop_
_chem_comp_bond.atom_id_1
_chem_comp_bond.atom_id_2
_chem_comp_bond.value_order
_chem_comp_bond.pdbx_aromatic_flag
C1 C2 SING N
'''


def job(tmp_path, **kwargs):
    return JobSpec(jobs_root=str(tmp_path), entities=[
        EntitySpec(entity_type=EntityType.PROTEIN, sequence='ACDE', ids=['AA']),
        EntitySpec(entity_type=EntityType.LIGAND, ccd_code='CUSTOM', ccd_codes=['CUSTOM', 'ATP'], ids=['L']),
    ], **kwargs)


def test_complete_input_roundtrip_and_draft(tmp_path):
    spec = job(tmp_path, af3_version='bh', user_ccd=CCD,
               bonded_atom_pairs=[(('AA', 2, 'SG'), ('L', 1, 'C1'))])
    spec.entities[0].description = 'retained protein description'
    data = build_af3_dict(spec)
    assert data['version'] == 4
    assert data['sequences'][1]['ligand']['ccdCodes'] == ['CUSTOM', 'ATP']
    path = tmp_path / 'input.json'
    path.write_text(json.dumps(data))
    imported = import_any_json(path)
    assert build_af3_dict(imported) == data
    store = JobStore(tmp_path / 'draft')
    store.save_current_draft(imported)
    assert build_af3_dict(store.load_current_draft()) == data
    imported.entities.reverse()
    assert build_af3_dict(imported)['bondedAtomPairs'] == data['bondedAtomPairs']
    assert imported.entities[0].ids == ['L']


def test_hw_compatibility_and_ccd_file_embedding(tmp_path):
    spec = job(tmp_path, user_ccd=CCD)
    spec.entities[0].description = 'BH only'
    assert build_af3_dict(spec)['version'] == 4
    from af3_tui.backend.chemistry import validate_execution_compatibility
    with pytest.raises(ValueError, match='HW execution script'):
        validate_execution_compatibility(spec)
    spec.entities[0].description = None
    spec.version = 4
    assert build_af3_dict(spec)['version'] == 4
    file = tmp_path / 'component.cif.gz'
    file.write_bytes(gzip.compress(CCD.encode()))
    spec.user_ccd, spec.user_ccd_path = None, str(file)
    assert build_af3_dict(spec)['userCCD'] == CCD
    path = tmp_path / 'input.json'
    data = build_af3_dict(spec)
    del data['userCCD']
    data['userCCDPath'] = file.name
    path.write_text(json.dumps(data))
    imported = import_any_json(path)
    assert imported.user_ccd == CCD and imported.user_ccd_path is None


@pytest.mark.parametrize('bond', [
    (('MISSING', 1, 'C'), ('L', 1, 'C1')),
    (('AA', 5, 'SG'), ('L', 1, 'C1')),
    (('AA', 2, 'SG'), ('L', 1, 'NO_ATOM')),
    (('L', 1, 'C1'), ('L', 1, 'C1')),
])
def test_bond_validation(tmp_path, bond):
    spec = job(tmp_path, user_ccd=CCD, bonded_atom_pairs=[bond])
    with pytest.raises(ValueError):
        validate_chemistry(spec)


def test_duplicate_and_smiles_bonds_rejected(tmp_path):
    bond = (('AA', 2, 'SG'), ('L', 1, 'C1'))
    spec = job(tmp_path, bonded_atom_pairs=[bond, tuple(reversed(bond))])
    with pytest.raises(ValueError, match='Duplicate'):
        validate_chemistry(spec)
    spec.bonded_atom_pairs = [bond]
    spec.entities[1].ccd_code = ''
    spec.entities[1].ccd_codes = []
    spec.entities[1].smiles = 'CC'
    with pytest.raises(ValueError, match='SMILES'):
        validate_chemistry(spec)


def test_large_chain_ids_and_reserving_imported_ids(tmp_path):
    assert len(set(chain_ids(1200))) == 1200
    spec = job(tmp_path)
    spec.entities[0].ids = []
    ensure_ids(spec)
    assert spec.entities[0].ids == ['A']
    assert spec.entities[1].ids == ['L']
    spec.entities[0].ids = ['L']
    with pytest.raises(ValueError, match='Duplicate'):
        ensure_ids(spec)
    with pytest.raises(ValueError, match='unique'):
        TemplateSpec(mmcif='data_x', query_indices=[0, 0], template_indices=[0, 1])


def test_unknown_fields_are_reported(tmp_path):
    data = build_af3_dict(job(tmp_path))
    data['sequences'][0]['protein']['unsupportedOption'] = True
    path = tmp_path / 'input.json'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='Unsupported entity'):
        import_any_json(path)
    assert 'Unsupported entity' in load_jobs_json(path)[0].error


async def click(pilot, screen, selector):
    screen.query_one(selector, Button).scroll_visible(animate=False, immediate=True)
    await pilot.pause()
    assert await pilot.click(selector)
    await pilot.pause()


def test_compose_entity_details_save_cancel_reopen_and_bond_rename(tmp_path):
    async def check():
        spec = job(tmp_path, user_ccd=CCD, bonded_atom_pairs=[(('AA', 2, 'SG'), ('L', 1, 'C1'))])
        compose = ComposeScreen(spec)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            await click(pilot, compose, '#btn_more')
            await click(pilot, compose, '#btn_entity_details')
            modal = app.screen
            assert isinstance(modal, EntityDetailsScreen)
            modal.query_one('#field_ids', Input).value = 'L'
            await click(pilot, modal, '#field_save')
            assert app.screen is modal
            assert compose.job.entities[0].ids == ['AA']
            modal.query_one('#field_ids', Input).value = 'RENAMED'
            compose.job.af3_version = 'bh'
            modal.query_one('#field_description', Input).value = 'protein annotation'
            await pilot.press('tab')
            await click(pilot, modal, '#field_save')
            assert app.screen is compose
            assert compose.job.entities[0].ids == ['RENAMED']
            assert compose.job.bonded_atom_pairs[0][0][0] == 'RENAMED'
            saved = compose.job.entities[0].model_copy(deep=True)
            await app.push_screen(EntityDetailsScreen(compose.job.entities[0], compose.job))
            modal = app.screen
            assert modal.query_one('#field_description', Input).value == 'protein annotation'
            modal.query_one('#field_description', Input).value = 'discard me'
            await click(pilot, modal, '#field_cancel')
            assert compose.job.entities[0] == saved
            draft = JobStore(tmp_path).load_current_draft()
            assert draft.entities[0].description == 'protein annotation'
            compose._selected = 1
            compose._load_editor(1)
            await app.push_screen(EntityDetailsScreen(compose.job.entities[1], compose.job, section="ligand"))
            modal = app.screen
            modal.query_one('#field_codes', Input).value = 'CUSTOM,ATP,NAG'
            await click(pilot, modal, '#field_save')
            assert compose.job.entities[1].component_codes == ['CUSTOM', 'ATP', 'NAG']
            assert build_af3_dict(compose.job)['sequences'][1]['ligand']['ccdCodes'] == ['CUSTOM', 'ATP', 'NAG']
    asyncio.run(check())


def test_rna_msa_off_inline_file_and_reopen(tmp_path):
    async def check():
        entity = EntitySpec(entity_type=EntityType.RNA, sequence='ACGU')
        compose = ComposeScreen(JobSpec(jobs_root=str(tmp_path), entities=[entity]))
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            assert compose.query_one('#btn_custom_msa', Button).display
            compose._open_entity_editor('custom-msa', CustomMsaEditorScreen, entity)
            await pilot.pause()
            modal = app.screen
            _press_radio(modal.query_one('#msa_mode', RadioSet), 2)
            await pilot.pause()
            await click(pilot, modal, '#save_msa')
            assert entity.unpaired_msa == '' and entity.paired_msa is None
            assert not compose.job.inferred_run_data_pipeline
            compose._open_entity_editor('custom-msa', CustomMsaEditorScreen, entity)
            await pilot.pause()
            modal = app.screen
            assert modal.query_one('#msa_mode', RadioSet).pressed_index == 2
            _press_radio(modal.query_one('#msa_mode', RadioSet), 3)
            modal.query_one('#msa_unpaired_text', TextArea).load_text('>query\nACGU\n')
            await pilot.pause()
            await click(pilot, modal, '#save_msa')
            assert entity.unpaired_msa == '>query\nACGU\n'
            path = tmp_path / 'rna.a3m.gz'
            path.write_bytes(gzip.compress(b'>query\nACGU\n'))
            compose._open_entity_editor('custom-msa', CustomMsaEditorScreen, entity)
            await pilot.pause()
            modal = app.screen
            _press_radio(modal.query_one('#msa_mode', RadioSet), 1)
            modal.query_one('#msa_unpaired_path', Input).value = str(path)
            await pilot.pause()
            await click(pilot, modal, '#save_msa')
            assert entity.unpaired_msa == '>query\nACGU\n' and entity.paired_msa is None
            compose._open_entity_editor('custom-msa', CustomMsaEditorScreen, entity)
            await pilot.pause()
            modal = app.screen
            _press_radio(modal.query_one('#msa_mode', RadioSet), 0)
            await pilot.pause()
            await click(pilot, modal, '#save_msa')
            assert entity.unpaired_msa is None and compose.job.inferred_run_data_pipeline
    asyncio.run(check())


def test_chemistry_editor_bonds_and_file_save(tmp_path):
    async def check():
        spec = job(tmp_path)
        path = tmp_path / 'ccd.cif'
        path.write_text(CCD)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            modal = JobChemistryScreen(spec)
            await app.push_screen(modal)
            modal.query_one('#ccd_mode', Select).value = 'file'
            modal.query_one('#user_ccd_path', Input).value = str(path)
            for side, chain, pos, atom in [('a', 'AA', 2, 'SG'), ('b', 'L', 1, 'C1')]:
                modal.query_one('#bond_' + side + '_chain', Select).value = chain
                modal.query_one('#bond_' + side + '_residue', Input).value = str(pos)
                modal.query_one('#bond_' + side + '_atom', Input).value = atom
            await click(pilot, modal, '#bond_add')
            assert len(modal.bonds) == 1
            await click(pilot, modal, '#chemistry_save')
            assert spec.user_ccd == CCD and spec.user_ccd_path is None
            assert spec.bonded_atom_pairs == [(('AA', 2, 'SG'), ('L', 1, 'C1'))]
    asyncio.run(check())


def test_reducing_copies_and_deleting_entity_handle_bonds(tmp_path):
    async def check():
        spec = job(tmp_path, bonded_atom_pairs=[(('AA', 2, 'SG'), ('L', 1, 'C1'))])
        compose = ComposeScreen(spec)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            compose.query_one('#ent_copies', Input).value = '2'
            replacement = compose._read_editor()
            assert replacement.ids[0] == 'AA' and len(set(replacement.ids)) == 2
            spec.entities[0] = replacement
            spec.bonded_atom_pairs = [((replacement.ids[1], 2, 'SG'), ('L', 1, 'C1'))]
            compose.query_one('#ent_copies', Input).value = '1'
            with pytest.raises(ValueError, match='拷贝|copies'):
                compose._read_editor()
            compose._remove_selected()
            assert not spec.bonded_atom_pairs
            assert spec.entities[0].ids == ['L']
    asyncio.run(check())


def test_smiles_editor_and_multi_component_main_editor_preserve_values(tmp_path):
    async def check():
        spec = job(tmp_path)
        compose = ComposeScreen(spec)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            compose._selected = 1
            compose._load_editor(1)
            await pilot.pause()
            assert compose._read_editor().component_codes == ['CUSTOM', 'ATP']
            modal = EntityDetailsScreen(spec.entities[1], spec, section="ligand")
            await app.push_screen(modal)
            modal.query_one('#field_ligand_mode', Select).value = 'smiles'
            modal.query_one('#field_smiles', Input).value = 'CCO'
            await click(pilot, modal, '#field_save')
            compose._load_editor(1)
            read = compose._read_editor()
            assert read.smiles == 'CCO' and read.component_codes == []
            spec.entities[1] = read
            assert build_af3_dict(spec)['sequences'][1]['ligand']['smiles'] == 'CCO'
    asyncio.run(check())


def test_custom_modifications_and_inline_template(tmp_path):
    from af3_tui.screens.entity_options import PtmEditorScreen, TemplateSettingsScreen

    async def check():
        entity = EntitySpec(entity_type=EntityType.PROTEIN, sequence='ACDE')
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            modal = PtmEditorScreen(entity)
            await app.push_screen(modal)
            await pilot.pause()
            modal._select_position(2)
            modal.query_one('#custom_mod_code', Input).value = 'CUSTOM'
            await click(pilot, modal, '#custom_mod_apply')
            await click(pilot, modal, '#save_mods')
            assert entity.modifications[0].ptm_type == 'CUSTOM'
            modal = TemplateSettingsScreen(entity)
            await app.push_screen(modal)
            _press_radio(modal.query_one('#tpl_mode', RadioSet), 3)
            await pilot.pause()
            modal.query_one('#template_source', Select).value = 'text'
            await pilot.pause()
            modal.query_one('#template_mmcif_text', TextArea).load_text('data_template\n')
            modal.query_one('#query_indices', Input).value = '0,1'
            modal.query_one('#template_indices', Input).value = '10,11'
            await click(pilot, modal, '#add_template')
            await click(pilot, modal, '#save_templates')
            assert entity.templates[0].mmcif == 'data_template\n'
            assert entity.templates[0].query_indices == [0, 1]
    asyncio.run(check())


def test_all_entity_descriptions_and_dry_run_materialization(tmp_path):
    from af3_tui.backend.dsub import DsubSubmitter

    spec = job(tmp_path, af3_version='bh', user_ccd=CCD)
    spec.entities.extend([
        EntitySpec(entity_type=EntityType.RNA, sequence='ACGU', ids=['RNA'], unpaired_msa=''),
        EntitySpec(entity_type=EntityType.DNA, sequence='ACGT', ids=['DNA']),
    ])
    for entity in spec.entities:
        entity.description = entity.entity_type.value + ' annotation'
    protein = spec.entities[0]
    protein.unpaired_msa = protein.paired_msa = ''
    protein.templates = []
    result = DsubSubmitter(JobStore(tmp_path / 'jobs')).submit(spec, dry_run=True)
    assert result.ok
    path = result.job_dir / 'input' / (spec.name + '.json')
    data = json.loads(path.read_text())
    assert len(data['sequences']) == 4
    assert all(next(iter(item.values()))['description'].endswith('annotation') for item in data['sequences'])
    assert build_af3_dict(import_any_json(path)) == data


@pytest.mark.parametrize('field,value', [('version', 99), ('version', True), ('dialect', 'unknown')])
def test_reject_unknown_schema_versions(tmp_path, field, value):
    data = build_af3_dict(job(tmp_path))
    data[field] = value
    path = tmp_path / 'input.json'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        import_any_json(path)


def test_more_menu_scrolls_in_small_terminal(tmp_path):
    async def check():
        compose = ComposeScreen(job(tmp_path))
        app = App()
        async with app.run_test(size=(80, 24)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            await click(pilot, compose, '#btn_more')
            menu = compose.query_one('#more_menu')
            assert menu.outer_size.height <= 24
            await click(pilot, compose, '#btn_close_options')
            assert menu.styles.visibility == 'hidden'
    asyncio.run(check())


@pytest.mark.parametrize('kind,fields', [
    ('ligand', {'ccdCodes': ['ATP'], 'smiles': 'CCO'}),
    ('ligand', {'ccdCodes': ['ATP'], 'smiles': ''}),
    ('protein', {'sequence': 'ACDE', 'unpairedMsa': '', 'unpairedMsaPath': 'query.a3m'}),
    ('protein', {'sequence': 'ACDE', 'pairedMsa': '>query\nACDE\n', 'pairedMsaPath': 'paired.a3m'}),
    ('rna', {'sequence': 'ACGU', 'unpairedMsa': '>query\nACGU\n', 'unpairedMsaPath': 'rna.a3m'}),
    ('protein', {'sequence': 'ACDE', 'templates': [
        {'mmcif': '', 'mmcifPath': 'template.cif', 'queryIndices': [0], 'templateIndices': [0]},
    ]}),
])
def test_import_rejects_conflicting_sources(tmp_path, kind, fields):
    data = {'name': 'conflict', 'dialect': 'alphafold3', 'version': 2, 'modelSeeds': [1],
            'sequences': [{kind: {'id': 'A', **fields}}]}
    path = tmp_path / 'input.json'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='Choose'):
        import_any_json(path)
    assert not load_jobs_json(path)[0].ok


def test_ligand_modes_hide_disable_and_serialize_only_selected_source(tmp_path):
    async def check():
        spec = JobSpec(jobs_root=str(tmp_path), entities=[
            EntitySpec(entity_type=EntityType.LIGAND, ccd_code='ATP'),
        ])
        compose = ComposeScreen(spec)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            ccd = compose.query_one('#ent_ccd', Select)
            smiles = compose.query_one('#ent_smiles', Input)
            assert ccd.display and not ccd.disabled
            assert not smiles.display and smiles.disabled
            smiles.value = 'CCO'
            assert compose._read_editor().component_codes == ['ATP']
            compose.query_one('#ent_ligand_mode', Select).value = 'smiles'
            await pilot.pause()
            assert not ccd.display and ccd.disabled
            assert smiles.display and not smiles.disabled
            entity = compose._read_editor()
            assert entity.smiles == 'CCO' and entity.component_codes == []
            modal = EntityDetailsScreen(spec.entities[0], spec, section="ligand")
            await app.push_screen(modal)
            await pilot.pause()
            assert modal.query_one('#field_codes', Input).display
            assert not modal.query_one('#field_smiles', Input).display
            modal.query_one('#field_ligand_mode', Select).value = 'smiles'
            await pilot.pause()
            assert modal.query_one('#field_codes', Input).disabled
            assert modal.query_one('#field_smiles', Input).display
            modal.query_one('#field_smiles', Input).value = 'CCO'
            await click(pilot, modal, '#field_save')
            assert spec.entities[0].component_codes == []
            assert spec.entities[0].smiles == 'CCO'
    asyncio.run(check())


def test_custom_ccd_and_template_source_controls_are_exclusive(tmp_path):
    from af3_tui.screens.entity_options import TemplateSettingsScreen

    async def check():
        spec = job(tmp_path)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            modal = JobChemistryScreen(spec)
            await app.push_screen(modal)
            await pilot.pause()
            path = modal.query_one('#user_ccd_path', Input)
            text = modal.query_one('#user_ccd_text', TextArea)
            assert not path.display and not text.display
            modal.query_one('#ccd_mode', Select).value = 'file'
            await pilot.pause()
            assert path.display and not path.disabled and not text.display and text.disabled
            modal.query_one('#ccd_mode', Select).value = 'text'
            await pilot.pause()
            assert text.display and not text.disabled and not path.display and path.disabled
            text.load_text(CCD)
            path.value = 'ignored-inactive.cif'
            await click(pilot, modal, '#chemistry_save')
            assert spec.user_ccd == CCD and spec.user_ccd_path is None
            modal = TemplateSettingsScreen(spec.entities[0])
            await app.push_screen(modal)
            _press_radio(modal.query_one('#tpl_mode', RadioSet), 3)
            await pilot.pause()
            path = modal.query_one('#template_path', Input)
            text = modal.query_one('#template_mmcif_text', TextArea)
            assert not path.display and not text.display
            assert modal.query_one('#template_source', Select).value == 'none'
            path.value = 'ignored-inactive.cif'
            modal.query_one('#template_source', Select).value = 'text'
            await pilot.pause()
            assert path.disabled and not path.display and text.display and not text.disabled
            text.load_text('data_template\n')
            modal.query_one('#query_indices', Input).value = '0'
            modal.query_one('#template_indices', Input).value = '0'
            await click(pilot, modal, '#add_template')
            assert modal.templates[0].mmcif == 'data_template\n'
            await click(pilot, modal, '#save_templates')
    asyncio.run(check())


@pytest.mark.parametrize('content', ['', CCD])
def test_custom_ccd_text_and_file_conflict(tmp_path, content):
    spec = job(tmp_path)
    data = build_af3_dict(spec)
    data['userCCD'] = content
    data['userCCDPath'] = 'custom.cif'
    path = tmp_path / 'input.json'
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError, match='Choose'):
        import_any_json(path)
    spec.user_ccd, spec.user_ccd_path = content, 'custom.cif'
    with pytest.raises(ValueError, match='Choose'):
        build_af3_dict(spec)


def test_entity_and_job_options_are_separate(tmp_path):
    async def check():
        spec = job(tmp_path)
        compose = ComposeScreen(spec)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            assert not list(compose.query_one('#more_menu').query('#btn_job_chemistry'))
            assert not compose.query_one('#btn_ligand_definition', Button).display
            await click(pilot, compose, '#btn_more')
            await click(pilot, compose, '#btn_entity_details')
            modal = app.screen
            assert modal.query('#field_ids')
            assert not modal.query('#field_codes')
            assert not modal.query('#field_version')
            await click(pilot, modal, '#field_cancel')
            compose._selected = 1
            compose._load_editor(1)
            await pilot.pause()
            assert compose.query_one('#btn_ligand_definition', Button).display
            await click(pilot, compose, '#btn_more')
            await click(pilot, compose, '#btn_ligand_definition')
            modal = app.screen
            assert modal.query('#field_codes')
            assert not modal.query('#field_ids')
            assert not modal.query('#field_description')
            await click(pilot, modal, '#field_cancel')
            await click(pilot, compose, '#btn_job_chemistry')
            modal = app.screen
            assert isinstance(modal, JobChemistryScreen)
            assert not modal.query('#chemistry_version')
            await click(pilot, modal, '#chemistry_save')
            assert spec.af3_version == 'hw'
            assert compose._selected == 1
    asyncio.run(check())


def test_job_chemistry_available_before_adding_entities(tmp_path):
    async def check():
        compose = ComposeScreen(JobSpec(jobs_root=str(tmp_path)))
        app = App()
        async with app.run_test(size=(80, 24)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            await click(pilot, compose, '#btn_job_chemistry')
            assert isinstance(app.screen, JobChemistryScreen)
            await click(pilot, app.screen, '#chemistry_cancel')
            assert app.screen is compose
    asyncio.run(check())


def test_clear_entity_resets_all_optional_fields_and_cached_editors(tmp_path):
    from af3_tui.backend.models import ProteinModification
    from af3_tui.screens.entity_options import TemplateSettingsScreen

    async def check():
        spec = job(tmp_path, af3_version='bh', user_ccd=CCD)
        spec.entities.append(EntitySpec(entity_type=EntityType.LIGAND, ccd_code='ATP', ids=['M']))
        protein = spec.entities[0]
        protein.description = 'clear me'
        protein.modifications = [ProteinModification(ptm_type='SEP', ptm_position=2)]
        protein.unpaired_msa = protein.paired_msa = '>query\nACDE\n'
        protein.unpaired_msa_path = protein.paired_msa_path = '/old/path.a3m'
        protein.templates = [TemplateSpec(mmcif='data_template', query_indices=[0], template_indices=[0])]
        protein.prepared_search_query = (EntityType.PROTEIN, 'ACDE')
        spec.flag_overrides = {'max_template_date': '2022-01-01', 'nhmmer_n_cpu': 4}
        spec.bonded_atom_pairs = [(('AA', 2, 'SG'), ('L', 1, 'C1')), (('L', 1, 'C2'), ('M', 1, 'PA'))]
        compose = ComposeScreen(spec)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            compose._open_entity_editor('custom-msa', CustomMsaEditorScreen, protein)
            await pilot.pause()
            await click(pilot, app.screen, '#cancel_msa')
            compose._open_entity_editor('template-settings', TemplateSettingsScreen, protein, job=spec)
            await pilot.pause()
            await click(pilot, app.screen, '#cancel_templates')
            compose._clear_current_options()
            await pilot.pause()
            cleared = spec.entities[0]
            assert cleared.ids == ['AA'] and cleared.sequence == 'ACDE' and cleared.copies == 1
            assert cleared.description is None and cleared.modifications == []
            assert cleared.unpaired_msa is None and cleared.paired_msa is None
            assert cleared.unpaired_msa_path is None and cleared.paired_msa_path is None
            assert cleared.templates is None and cleared.prepared_search_query is None
            assert spec.bonded_atom_pairs == [(('L', 1, 'C2'), ('M', 1, 'PA'))]
            assert spec.user_ccd == CCD and spec.af3_version == 'bh'
            assert spec.flag_overrides == {'nhmmer_n_cpu': 4}
            draft = JobStore(tmp_path).load_current_draft()
            assert draft.entities[0] == cleared
            body = build_af3_dict(draft)['sequences'][0]['protein']
            assert set(body) == {'id', 'sequence'}
            compose._open_entity_editor('custom-msa', CustomMsaEditorScreen, cleared)
            await pilot.pause()
            modal = app.screen
            assert modal.query_one('#msa_mode', RadioSet).pressed_index == 0
            assert modal.query_one('#msa_unpaired_path', Input).value == ''
            assert modal.query_one('#msa_unpaired_text', TextArea).text == ''
            await click(pilot, modal, '#cancel_msa')
            compose._open_entity_editor('template-settings', TemplateSettingsScreen, cleared, job=spec)
            await pilot.pause()
            modal = app.screen
            assert modal.templates == []
            assert modal.query_one('#template_source', Select).value == 'none'
            assert modal.query_one('#template_date', Input).value == ''
            await click(pilot, modal, '#cancel_templates')
    asyncio.run(check())


def test_clear_ligand_resets_none_and_can_reconfigure(tmp_path):
    async def check():
        spec = JobSpec(jobs_root=str(tmp_path), entities=[
            EntitySpec(entity_type=EntityType.LIGAND, smiles='CCO', ids=['L'], description='clear me'),
        ], af3_version='bh')
        compose = ComposeScreen(spec)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            compose._clear_current_options()
            await pilot.pause()
            assert compose.query_one('#ent_ligand_mode', Select).value == 'none'
            assert not isinstance(compose.query_one('#ent_ccd', Select).value, str)
            assert compose.query_one('#ent_smiles', Input).value == ''
            assert spec.entities[0].description is None
            assert spec.entities[0].component_codes == [] and spec.entities[0].smiles == ''
            assert JobStore(tmp_path).load_current_draft().entities[0].smiles == ''
            await click(pilot, compose, '#btn_more')
            await click(pilot, compose, '#btn_ligand_definition')
            modal = app.screen
            assert modal.query_one('#field_ligand_mode', Select).value == 'none'
            assert not modal.query_one('#field_codes', Input).display
            assert not modal.query_one('#field_smiles', Input).display
            modal.query_one('#field_ligand_mode', Select).value = 'ccd'
            modal.query_one('#field_codes', Input).value = 'ATP'
            await click(pilot, modal, '#field_save')
            assert spec.entities[0].component_codes == ['ATP']
            await click(pilot, compose, '#btn_more')
            await click(pilot, compose, '#btn_ligand_definition')
            modal = app.screen
            modal.query_one('#field_ligand_mode', Select).value = 'none'
            await click(pilot, modal, '#field_save')
            assert spec.entities[0].component_codes == []
            assert compose.query_one('#ent_ligand_mode', Select).value == 'none'
            compose._clear_current_options()
            await pilot.pause()
            assert compose.query_one('#ent_ligand_mode', Select).value == 'none'
            assert spec.entities[0].ccd_code == '' and spec.entities[0].ccd_codes == []
    asyncio.run(check())


def test_job_chemistry_reset_save_and_cancel(tmp_path):
    async def check():
        spec = job(tmp_path, user_ccd=CCD, bonded_atom_pairs=[(('AA', 2, 'SG'), ('L', 1, 'C1'))])
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            for save in (False, True):
                modal = JobChemistryScreen(spec)
                await app.push_screen(modal)
                await click(pilot, modal, '#chemistry_reset')
                assert modal.bonds == []
                assert modal.query_one('#ccd_mode', Select).value == 'none'
                assert modal.query_one('#user_ccd_text', TextArea).text == ''
                assert modal.query_one('#user_ccd_path', Input).value == ''
                await click(pilot, modal, '#chemistry_save' if save else '#chemistry_cancel')
                if not save:
                    assert spec.user_ccd == CCD and spec.bonded_atom_pairs
            assert spec.user_ccd is None and spec.user_ccd_path is None
            assert spec.bonded_atom_pairs == []
            data = build_af3_dict(spec)
            assert 'userCCD' not in data and 'bondedAtomPairs' not in data
    asyncio.run(check())


def test_clear_uncommitted_ligand_does_not_change_previous_entity(tmp_path):
    async def check():
        spec = job(tmp_path)
        compose = ComposeScreen(spec)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(compose)
            await pilot.pause()
            old = [entity.model_dump() for entity in spec.entities]
            compose._adding_new_entity = True
            compose.query_one('#ent_type', Select).value = EntityType.LIGAND
            compose.query_one('#ent_ligand_mode', Select).value = 'smiles'
            compose.query_one('#ent_smiles', Input).value = 'CCO'
            await pilot.pause()
            compose._clear_current_options()
            await pilot.pause()
            assert compose.query_one('#ent_ligand_mode', Select).value == 'none'
            assert compose.query_one('#ent_smiles', Input).value == ''
            assert [entity.model_dump() for entity in spec.entities] == old
    asyncio.run(check())


@pytest.mark.parametrize('version', [1, 2, 3, 4])
def test_json_version_does_not_select_execution_script(tmp_path, version):
    spec = job(tmp_path)
    spec.version = version
    data = build_af3_dict(spec)
    assert data['version'] == version
    path = tmp_path / 'input.json'
    path.write_text(json.dumps(data))
    imported = import_any_json(path)
    assert imported.af3_version == 'hw'
    assert imported.version == version
    imported.af3_version = 'bh'
    assert build_af3_dict(imported) == data


def test_descriptions_are_preserved_without_inferred_script_selection(tmp_path):
    from af3_tui.backend.json_builder import write_af3_json
    from af3_tui.backend.dsub import DsubSubmitter

    spec = job(tmp_path)
    spec.entities[0].description = 'JSON metadata, not an execution setting'
    data = build_af3_dict(spec)
    assert data['version'] == 4 and spec.af3_version == 'hw'
    path = tmp_path / 'input.json'
    path.write_text(json.dumps(data))
    imported = import_any_json(path)
    assert imported.af3_version == 'hw'
    assert build_af3_dict(imported) == data
    store = JobStore(tmp_path / 'jobs')
    result = DsubSubmitter(store).submit(imported, dry_run=True)
    assert not result.ok and 'HW execution script' in result.message
    assert not list(store.root.iterdir())
    imported.af3_version = 'bh'
    assert build_af3_dict(imported) == data
    prepared = tmp_path / 'preparation.json'
    write_af3_json(imported, prepared, target_script='bh', preparation=True)
    preparation = json.loads(prepared.read_text())
    assert preparation['version'] == 2
    assert 'description' not in preparation['sequences'][0]['protein']
    assert imported.entities[0].description is not None


def test_script_selected_in_preview_not_chemical_settings(tmp_path):
    from af3_tui.screens.preview import PreviewScreen

    async def check():
        spec = job(tmp_path)
        spec.entities[0].description = 'annotation'
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            compose = ComposeScreen(spec)
            await app.push_screen(compose)
            await pilot.pause()
            compose.action_preview()
            await pilot.pause()
            preview = app.screen
            assert isinstance(preview, PreviewScreen)
            version = preview.query_one('#af3_version', Select)
            assert version.value == 'bh'
            assert preview._apply_submission_fields()
            assert preview.job.af3_version == 'bh'
            assert build_af3_dict(preview.job)['version'] == 4
            version.value = 'hw'
            assert not preview._apply_submission_fields()
    asyncio.run(check())


def test_description_editing_does_not_change_execution_script(tmp_path):
    async def check():
        spec = job(tmp_path)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            modal = EntityDetailsScreen(spec.entities[0], spec)
            await app.push_screen(modal)
            modal.query_one('#field_description', Input).value = 'JSON metadata'
            await click(pilot, modal, '#field_save')
            assert spec.entities[0].description == 'JSON metadata'
            assert spec.af3_version == 'hw'
            assert build_af3_dict(spec)['version'] == 4
    asyncio.run(check())



def test_preview_summarizes_all_configured_json_fields(tmp_path):
    from af3_tui.screens.preview import PreviewScreen
    spec = job(tmp_path, af3_version='bh', user_ccd=CCD,
               bonded_atom_pairs=[(('AA', 2, 'SG'), ('L', 1, 'C1'))])
    protein = spec.entities[0]
    protein.description = '[red]annotation[/red]'
    from af3_tui.backend.models import ProteinModification
    protein.modifications = [ProteinModification(
        ptm_type='SEP', ptm_position=2)]
    protein.unpaired_msa = '>query\nACDE\n'
    protein.paired_msa = ''
    protein.templates = [TemplateSpec(mmcif='data_inline', query_indices=[0, 2], template_indices=[5, 7])]
    spec.entities.extend([
        EntitySpec(entity_type=EntityType.RNA, sequence='ACGU', ids=['R'],
                   unpaired_msa_path=str(tmp_path / 'rna msa.a3m')),
        EntitySpec(entity_type=EntityType.DNA, sequence='ACGT', ids=['D'],
                   modifications=[{'modification_type': '5MC', 'base_position': 1}]),
        EntitySpec(entity_type=EntityType.LIGAND, smiles='CCO', ids=['S']),
    ])
    preview = PreviewScreen(spec)
    summary = preview._input_options_summary()
    for expected in ('dialect: alphafold3', 'JSON version: 4', 'id: AA', '[red]annotation[/red]',
                     'sequence:', 'modifications: 1', '2:SEP', '1:5MC', 'unpairedMsa:',
                     'pairedMsa:', 'templates: 1', 'queryIndices→templateIndices (2): 0→5, 2→7',
                     'unpairedMsaPath: ' + str(tmp_path / 'rna msa.a3m'),
                     'ccdCodes (2): CUSTOM, ATP', 'smiles: CCO', 'bondedAtomPairs: 1',
                     'AA:2:SG ↔ L:1:C1', 'userCCD:'):
        assert expected in summary
    assert CCD not in summary and '>query' not in summary and 'data_inline' not in summary
    assert preview._summary_rows()[1][2] == 'CUSTOM, ATP'
    assert len(preview._brief('A' * 10000)) == 100


def test_preview_summarizes_empty_and_file_options(tmp_path):
    from af3_tui.screens.preview import PreviewScreen
    spec = job(tmp_path)
    spec.entities[0].unpaired_msa = ''
    spec.entities[0].paired_msa_path = str(tmp_path / 'paired.a3m')
    spec.entities[0].templates = []
    spec.entities[0].description = ''
    ccd_file = tmp_path / 'custom.cif'
    ccd_file.write_text(CCD)
    spec.user_ccd_path = str(ccd_file)
    preview = PreviewScreen(spec)
    summary = preview._input_options_summary()
    assert 'userCCDPath: ' + str(ccd_file) in summary
    assert 'pairedMsaPath: ' + str(tmp_path / 'paired.a3m') in summary
    assert 'unpairedMsa:' in summary and 'templates:' in summary and 'description:' in summary
    assert CCD not in summary
    spec.entities[0].templates = [TemplateSpec(mmcif_path='/shared/template.cif',
                                              query_indices=[0], template_indices=[2])]
    assert '/shared/template.cif' in preview._input_options_summary()
    spec.entities[0].templates = None
    spec.entities[0].unpaired_msa = None
    summary = preview._input_options_summary()
    assert 'templates:' not in summary and 'unpairedMsa:' not in summary


@pytest.mark.parametrize('size', [(80, 24), (120, 45)])
def test_preview_options_overview_renders_and_scrolls(tmp_path, size):
    from af3_tui.screens.preview import PreviewScreen
    from textual.widgets import Static
    async def check():
        spec = job(tmp_path, af3_version='bh', user_ccd=CCD)
        spec.entities[0].description = '[red]literal description[/red]'
        spec.entities[0].templates = []
        app = App()
        async with app.run_test(size=size) as pilot:
            screen = PreviewScreen(spec)
            await app.push_screen(screen)
            await pilot.pause()
            overview = screen.query_one('#input_options_summary', Static)
            assert overview.size.height > 0
            assert 'description: [red]literal description[/red]' in str(overview.render())
            overview.scroll_visible(animate=False, immediate=True)
            await pilot.pause()
            await click(pilot, screen, '#btn_back')
            assert app.screen is not screen
    asyncio.run(check())
