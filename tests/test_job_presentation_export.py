import asyncio
import json
import zipfile

import pytest
from textual.widgets import Button

from af3_tui.backend.exporter import export_job_archive
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.screens.compose import ComposeScreen
from af3_tui.screens.history import HistoryScreen
from af3_tui.screens.preview import PreviewScreen
from af3_tui.state import new_job_spec
from test_control_layout import StyledApp


@pytest.fixture(autouse=True)
def restore_event_loop_policy():
    original = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
    try:
        yield
    finally:
        asyncio.set_event_loop_policy(original)


def test_default_name_is_stable_and_custom_names_are_preserved():
    assert new_job_spec().name == JobSpec().name == 'af3-job'
    assert JobSpec(name='').name == 'af3-job'
    for name in ('af3-job', 'af3_job', 'imported job', 'custom-name'):
        spec = JobSpec(name=name)
        original = spec.name
        assert PreviewScreen(spec).job.name == original
        assert PreviewScreen(spec).job.name == original


@pytest.mark.parametrize('size', [(80, 24), (120, 45), (180, 50), (240, 60)])
def test_entity_frames_align_with_their_four_buttons(tmp_path, size):
    async def check():
        app = StyledApp()
        spec = JobSpec(jobs_root=str(tmp_path), entities=[
            EntitySpec(entity_type=EntityType.PROTEIN, sequence='ACDE')])
        async with app.run_test(size=size) as pilot:
            screen = ComposeScreen(spec)
            await app.push_screen(screen)
            await pilot.pause()
            for frame_id, first_id, last_id in (
                ('entity_sidebar', 'btn_move_up', 'btn_clear'),
                ('editor', 'btn_job_chemistry', 'btn_import'),
            ):
                frame = screen.query_one('#' + frame_id).region
                first = screen.query_one('#' + first_id).region
                last = screen.query_one('#' + last_id).region
                assert frame.x == first.x
                assert frame.right == last.right
            assert screen.query_one('#entity_sidebar').region.right < screen.query_one('#editor').region.x
    asyncio.run(check())


@pytest.mark.parametrize('status', ['failed', 'submit_failed', 'running', 'completed'])
@pytest.mark.parametrize('empty', [False, True])
def test_export_partial_or_empty_output_directory(tmp_path, status, empty):
    job_dir = tmp_path / 'job'
    output = job_dir / 'output'
    output.mkdir(parents=True)
    if not empty:
        (output / 'partial').mkdir()
        (output / 'partial' / 'features.json').write_text('partial content')
        (output / 'job_data.json').write_text('{}')
    meta = {'status': status, 'name': 'partial', 'spec': {}}
    archive = export_job_archive(job_dir, meta)
    with zipfile.ZipFile(archive) as handle:
        assert 'output/' in handle.namelist()
        if not empty:
            assert handle.read('output/partial/features.json') == b'partial content'
    assert not archive.with_suffix('.zip.tmp').exists()


def test_complete_export_keeps_server_format(tmp_path):
    output = tmp_path / 'output'
    sample = output / 'seed-1_sample-0'
    sample.mkdir(parents=True)
    (output / 'job_data.json').write_text(json.dumps({'sequences': []}))
    (output / 'TERMS_OF_USE.md').write_text('terms')
    for name in ('model.cif', 'confidences.json', 'summary_confidences.json'):
        (sample / name).write_text('content')
    archive = export_job_archive(tmp_path, {'name': 'complete', 'status': 'failed', 'spec': {}})
    with zipfile.ZipFile(archive) as handle:
        assert 'fold_complete_model_0.cif' in handle.namelist()
        assert 'fold_complete_job_request.json' in handle.namelist()
        assert 'terms_of_use.md' in handle.namelist()


def test_export_rejects_missing_or_external_directory(tmp_path):
    job = tmp_path / 'job'
    job.mkdir()
    with pytest.raises(FileNotFoundError):
        export_job_archive(job, {})
    outside = tmp_path / 'outside'
    outside.mkdir()
    with pytest.raises(ValueError, match='outside'):
        export_job_archive(job, {'paths': {'output': str(outside)}})


def test_failed_job_export_button_uses_directory_existence(tmp_path, monkeypatch):
    async def check():
        screen = HistoryScreen(JobSpec(jobs_root=str(tmp_path)))
        monkeypatch.setattr(screen, '_sync_donau_statuses', lambda: None)
        job_dir = screen.store.job_dir_for('failed-job')
        output = job_dir / 'output'
        output.mkdir(parents=True)
        meta = {'job_id': 'failed-job', 'status': 'failed'}
        app = StyledApp()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(screen)
            await app.workers.wait_for_complete()
            await pilot.pause()
            screen._set_detail_refresh_enabled(meta)
            assert not screen.query_one('#btn_export', Button).disabled
            calls = []
            monkeypatch.setattr(screen, '_selected_meta', lambda: meta)
            monkeypatch.setattr(screen, '_run_export', calls.append)
            screen._export()
            assert calls == ['failed-job']
            assert screen.query_one('#btn_export', Button).disabled
            screen._exporting = False
            output.rmdir()
            screen._set_detail_refresh_enabled(meta)
            assert screen.query_one('#btn_export', Button).disabled
    asyncio.run(check())
