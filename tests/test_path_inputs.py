"""Verify real path completion after source controls are shown and enabled."""
import asyncio

import pytest
from textual.app import App
from textual.widgets import Input, RadioButton, RadioSet, Select

from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.path_input import PathAutocompleteInput
from af3_tui.screens.advanced import AdvancedScreen
from af3_tui.screens.compose import ComposeScreen
from af3_tui.screens.entity_options import CustomMsaEditorScreen, TemplateSettingsScreen
from af3_tui.screens.field_options import JobChemistryScreen


@pytest.fixture(autouse=True)
def restore_event_loop_policy():
    original = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
    try:
        yield
    finally:
        asyncio.set_event_loop_policy(original)


@pytest.mark.parametrize('key', ['tab', 'right'])
def test_ccd_file_path_accepts_keyboard_completion(tmp_path, key):
    async def check():
        target = tmp_path / 'custom component.cif'
        target.write_text('data_example\n')
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            screen = JobChemistryScreen(JobSpec(jobs_root=str(tmp_path)))
            await app.push_screen(screen)
            screen.query_one('#ccd_mode', Select).value = 'file'
            await pilot.pause()
            path = screen.query_one('#user_ccd_path', PathAutocompleteInput)
            assert path.display and not path.disabled
            path.scroll_visible(animate=False, immediate=True)
            path.focus()
            path.value = str(tmp_path / 'cust')
            path.cursor_position = len(path.value)
            await pilot.pause()
            assert path._suggestion == str(target)
            await pilot.press(key)
            assert path.value == str(target)
            assert screen.focused is path
    asyncio.run(check())


def test_import_format_order_and_parser(tmp_path, monkeypatch):
    dialects = []

    def load_jobs(path, *, expected_dialect):
        dialects.append(expected_dialect)
        return []

    monkeypatch.setattr("af3_tui.screens.compose.load_jobs_json", load_jobs)

    async def check():
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            screen = ComposeScreen(JobSpec(jobs_root=str(tmp_path)))
            await app.push_screen(screen)
            screen._open_import_form()
            formats = screen.query_one("#import_format", RadioSet)
            assert [b.id for b in formats.query(RadioButton)] == ["import_alphafold", "import_server"]
            assert formats.pressed_index == 0
            screen.query_one("#import_path", Input).value = str(tmp_path / "job.json")
            screen._parse_import()
            formats.focus()
            await pilot.press("down", "space")
            screen._parse_import()
            assert dialects == ["alphafold3", "alphafoldserver"]

    asyncio.run(check())


def test_all_molecular_file_and_directory_inputs_use_shared_widget(tmp_path):
    async def check():
        entity = EntitySpec(entity_type=EntityType.PROTEIN, sequence='ACDE')
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            screens = [
                (ComposeScreen(JobSpec(jobs_root=str(tmp_path), entities=[entity])), ['import_path']),
                (CustomMsaEditorScreen(entity), ['msa_paired_path', 'msa_unpaired_path']),
                (TemplateSettingsScreen(entity), ['template_mapping_path', 'template_mmcif_dir', 'template_path']),
                (JobChemistryScreen(JobSpec(jobs_root=str(tmp_path))), ['user_ccd_path']),
            ]
            for screen, ids in screens:
                await app.push_screen(screen)
                await pilot.pause()
                for widget_id in ids:
                    widget = screen.query_one('#' + widget_id, Input)
                    assert isinstance(widget, PathAutocompleteInput), widget_id
                    assert widget.suggester is not None
                await app.pop_screen()
    asyncio.run(check())


def test_advanced_paths_and_dynamically_added_database_path_complete(tmp_path):
    async def check():
        target = tmp_path / 'database-directory'
        target.mkdir()
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            screen = AdvancedScreen(JobSpec(jobs_root=str(tmp_path)))
            await app.push_screen(screen)
            await pilot.pause()
            for widget_id in ('model_dir', 'flag__pdb_database_path', 'flag__jax_compilation_cache_dir',
                              'flag__db_dir__0', 'flag__shards_db_dir__0'):
                assert isinstance(screen.query_one('#' + widget_id, Input), PathAutocompleteInput)
            await screen._add_path_row('db_dir')
            await pilot.pause()
            paths = list(screen.query_one('#flag__db_dir__paths').query(PathAutocompleteInput))
            assert len(paths) >= 2
            path = paths[-1]
            path.scroll_visible(animate=False, immediate=True)
            path.focus()
            path.value = str(tmp_path / 'data')
            path.cursor_position = len(path.value)
            await pilot.pause()
            await pilot.press('tab')
            assert path.value == str(target) + '/'
    asyncio.run(check())


@pytest.mark.parametrize('prefix', ['~', '$AF3_PATH_TEST', '${AF3_PATH_TEST}'])
@pytest.mark.parametrize('action', ['tab', 'right', 'blur', 'enter'])
def test_shared_path_widget_expands_special_directories(tmp_path, monkeypatch, prefix, action):
    from textual.widgets import Button
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('AF3_PATH_TEST', str(tmp_path))
    target = tmp_path / 'custom file.cif'
    target.write_text('data_x')
    async def check():
        app = App()
        async with app.run_test() as pilot:
            path = PathAutocompleteInput(id='path')
            await app.mount(path, Button('Save', id='save'))
            path.focus()
            path.value = prefix + ('/custom' if action in ('tab', 'right') else '/custom file.cif')
            path.cursor_position = len(path.value)
            await pilot.pause()
            if action == 'blur':
                app.query_one('#save', Button).focus()
                await pilot.pause()
            else:
                await pilot.press(action)
            assert path.value == str(target)
    asyncio.run(check())


def test_path_expansion_is_literal_and_keeps_partial_tokens(tmp_path, monkeypatch):
    from af3_tui.path_input import normalize_path, _path_suggestion
    monkeypatch.setenv('HOME', str(tmp_path))
    assert normalize_path('~/a b') == str(tmp_path / 'a b')
    assert normalize_path('./a') == './a'
    assert normalize_path('../a') == '../a'
    assert normalize_path('$AF3_UNDEFINED_TOKEN/a') == '$AF3_UNDEFINED_TOKEN/a'
    assert normalize_path('$(touch should-not-run)') == '$(touch should-not-run)'
    assert _path_suggestion('~missing_af3_user_90210/') == ''
