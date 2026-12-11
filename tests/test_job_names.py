"""Validate job names before they become directory or JSON file names."""
import asyncio
import json

import pytest
from pydantic import ValidationError
from textual.widgets import Button, Input, Static

from af3_tui.backend.dsub import DsubSubmitter
from af3_tui.backend.json_builder import load_jobs_json
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec, job_name_error
from af3_tui.backend.store import JobStore
from af3_tui.screens.history import RenameJobScreen
from af3_tui.screens.preview import PreviewScreen
from test_control_layout import StyledApp


@pytest.fixture(autouse=True)
def restore_event_loop_policy():
    original = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
    try:
        yield
    finally:
        asyncio.set_event_loop_policy(original)


@pytest.mark.parametrize('name', ['.', '..', '../outside', '/absolute', 'a/b', 'a\\b',
                                  'a\x00b', 'a\nb', 'a\tb', 'a\x7fb', 'a\x85b',
                                  ' leading', 'trailing ', 'a' * 121, '中文' * 21])
def test_invalid_names_are_rejected_without_sanitizing(name):
    assert job_name_error(name)
    with pytest.raises(ValidationError):
        JobSpec(name=name)


@pytest.mark.parametrize('name', ['af3-job', 'protein_1.2', '中文作业', 'a' * 120,
                                  '中文' * 20, 'job with spaces', '2026-12-11_12:30'])
def test_valid_filename_names_are_preserved(name):
    assert job_name_error(name) is None
    assert JobSpec(name=name).name == name


def test_import_reports_invalid_name(tmp_path):
    path = tmp_path / 'invalid.json'
    path.write_text(json.dumps({'dialect': 'alphafold3', 'version': 1,
                                'name': '../outside', 'sequences': []}))
    entry = load_jobs_json(path)[0]
    assert entry.job is None and 'path separators' in entry.error


def test_mutated_invalid_name_never_creates_files(tmp_path):
    store = JobStore(tmp_path / 'jobs')
    spec = JobSpec(entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence='ACDE')])
    spec.name = '../outside'
    result = DsubSubmitter(store).submit(spec, dry_run=True)
    assert not result.ok and 'path separators' in result.message
    with pytest.raises(ValueError, match='path separators'):
        store.create_job_dir(spec)
    with pytest.raises(ValueError, match='path separators'):
        store.materialize(spec)
    assert not list(store.root.iterdir())


def test_rejected_rename_keeps_saved_name(tmp_path):
    store = JobStore(tmp_path)
    job_dir = store.create_job_dir(JobSpec())
    store.write_meta(job_dir, {'name': 'old', 'spec': {'name': 'old'}})
    with pytest.raises(ValueError):
        store.rename_job(job_dir.name, '../outside')
    assert store.read_meta(job_dir)['name'] == 'old'


def test_preview_validation_rejects_names_and_recovers(tmp_path):
    async def check():
        app = StyledApp()
        spec = JobSpec(jobs_root=str(tmp_path), entities=[
            EntitySpec(entity_type=EntityType.PROTEIN, sequence='ACDE')])
        async with app.run_test(size=(120, 45)) as pilot:
            screen = PreviewScreen(spec)
            await app.push_screen(screen)
            await pilot.pause()
            name = screen.query_one('#job_name', Input)
            error = screen.query_one('#job_name_error', Static)
            assert not error.display
            for value in ('../outside', '.', 'a/b', 'a' * 121, '', 'name '):
                name.value = value
                await pilot.pause()
                assert error.display
                assert screen.query_one('#btn_submit', Button).disabled
                assert not screen._apply_submission_fields()
                assert spec.name == 'af3-job'
            name.value = '中文作业-1'
            await pilot.pause()
            assert not error.display
            assert not screen.query_one('#btn_submit', Button).disabled
            assert screen._apply_submission_fields()
            assert spec.name == '中文作业-1'
    asyncio.run(check())


def test_rename_modal_stays_open_for_invalid_filename():
    async def check():
        app = StyledApp()
        async with app.run_test(size=(120, 45)) as pilot:
            screen = RenameJobScreen('original')
            await app.push_screen(screen)
            screen.query_one('#rename_job_input', Input).value = 'a/b'
            await pilot.click('#btn_rename_job_confirm')
            await pilot.pause()
            assert app.screen is screen
            await pilot.pause(0.5)
            screen.query_one('#rename_job_input', Input).value = 'renamed'
            await pilot.click('#btn_rename_job_confirm')
            await pilot.pause()
            assert app.screen is not screen
    asyncio.run(check())
