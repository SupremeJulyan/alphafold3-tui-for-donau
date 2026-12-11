"""Defaults stay inherited in drafts/clones, while submitted snapshots stay fixed."""
import asyncio
from copy import deepcopy
from pathlib import Path
from shutil import copytree

import pytest
import yaml
from textual.widgets import Input, Select

from af3_tui.app import Af3TuiApp

from af3_tui.backend import config
from af3_tui.backend.exporter import _server_job_request
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.store import JobStore, editable_job_spec
from af3_tui.screens.advanced import AdvancedScreen
from af3_tui.screens.history import HistoryScreen
from af3_tui.screens.preview import PreviewScreen
from test_control_layout import StyledApp


@pytest.fixture
def site(tmp_path, monkeypatch):
    source = tmp_path / 'config'
    copytree(config.config_dir(), source)
    monkeypatch.setattr(config, 'config_dir', lambda: source)
    monkeypatch.setattr(Path, 'home', lambda: tmp_path / 'home')
    def update(count):
        path = source / 'run_alphafold_flags.yaml'
        registry = yaml.safe_load(path.read_text())
        for flag in registry['flags']:
            if flag['name'] == 'db_dir':
                flag['default'] = [str(tmp_path / 'resources/public_databases')]
            elif flag['name'] == 'shards_db_dir':
                flag['default'] = [str(tmp_path / f'resources/public_databases_shards_{count}')]
            elif flag['name'] == 'max_template_date':
                flag['default'] = f'202{count % 10}-01-01'
        path.write_text(yaml.safe_dump(registry))
        config.reload_config()
    update(64)
    yield update
    config.reload_config()


@pytest.fixture(autouse=True)
def restore_event_loop_policy():
    original = asyncio.get_event_loop_policy()
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
    try:
        yield
    finally:
        asyncio.set_event_loop_policy(original)


def spec(**kwargs):
    return JobSpec(entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence='ACDE')], **kwargs)


def test_new_snapshot_preserves_intent_and_clone_follows_new_defaults(tmp_path, site):
    store = JobStore(tmp_path / 'jobs')
    original = spec()
    first = store.materialize(original)
    meta = store.read_meta(first)
    assert meta['settings_version'] == 2
    assert meta['spec']['flag_overrides'] == {}
    assert 'shards_64' in meta['resolved_flags']['shards_db_dir'][0]
    first_script = (first / 'job_run.sh').read_text()
    assert 'shards_64' in first_script
    site(72)
    screen = HistoryScreen(JobSpec(jobs_root=str(store.root)))
    cloned = screen._clone_spec(meta)
    assert cloned.flag_overrides == {}
    assert cloned.entities == original.entities
    second = store.materialize(cloned)
    assert 'shards_72' in (second / 'job_run.sh').read_text()
    assert (first / 'job_run.sh').read_text() == first_script
    assert store.read_meta(first)['resolved_flags'] == meta['resolved_flags']
    request = _server_job_request(meta, 'job')
    assert request['sequences'][0]['proteinChain']['maxTemplateDate'] == '2024-01-01'


def test_explicit_path_equal_to_old_default_remains_explicit(tmp_path, site):
    old_path = config.system_database_directories()['shards_db_dir']
    original = spec(flag_overrides={'shards_db_dir': old_path, 'jackhmmer_n_cpu': 3})
    store = JobStore(tmp_path / 'jobs')
    first = store.materialize(original)
    site(72)
    cloned = editable_job_spec(store.read_meta(first))
    assert cloned.flag_overrides == original.flag_overrides
    second = store.materialize(cloned)
    assert 'shards_64' in (second / 'job_run.sh').read_text()
    screen = AdvancedScreen(cloned)
    assert screen._database_overrides['shards_db_dir'] == old_path


def test_legacy_draft_drops_known_default_but_preserves_custom_values(tmp_path, site):
    old_shards = config.system_database_directories()['shards_db_dir']
    flags = {'shards_db_dir': old_shards, 'jackhmmer_n_cpu': 3, 'max_template_date': '2010-01-01'}
    legacy = {'spec': spec(flag_overrides=flags).model_dump(mode='json'),
              'status': 'saved_draft'}
    untouched = deepcopy(legacy)
    site(72)
    clean = editable_job_spec(legacy)
    assert 'shards_db_dir' not in clean.flag_overrides
    assert clean.flag_overrides['jackhmmer_n_cpu'] == 3
    assert clean.flag_overrides['max_template_date'] == '2010-01-01'
    assert legacy == untouched
    store = JobStore(tmp_path / 'jobs')
    store.current_draft_dir.mkdir()
    store.write_meta(store.current_draft_dir, legacy)
    restored = store.load_current_draft()
    assert restored.flag_overrides == clean.flag_overrides
    store.save_current_draft(restored)
    assert store.read_meta(store.current_draft_dir)['settings_version'] == 2
    assert store.load_current_draft() == restored
    output = store.materialize(restored)
    assert 'shards_72' in (output / 'job_run.sh').read_text()


def test_legacy_custom_database_path_is_retained(tmp_path, site):
    site(72)
    custom = str(tmp_path / 'custom/public_databases_shards_64')
    legacy = {'spec': spec(flag_overrides={'shards_db_dir': [custom]}).model_dump(mode='json')}
    assert editable_job_spec(legacy).flag_overrides['shards_db_dir'] == [custom]


def test_explicit_draft_keeps_its_paths_even_when_equal_to_defaults(tmp_path, site):
    original = spec(flag_overrides={'shards_db_dir': config.system_database_directories()['shards_db_dir']})
    store = JobStore(tmp_path / 'jobs')
    store.save_current_draft(original)
    site(72)
    assert store.load_current_draft().flag_overrides == original.flag_overrides


def test_settings_show_only_explicit_paths_and_unchanged_save_does_not_freeze_defaults(tmp_path, site, monkeypatch):
    from af3_tui.screens import advanced
    site(72)
    def unexpected_save(_):
        raise AssertionError('Unchanged settings must not write defaults')
    monkeypatch.setattr(advanced, 'save_user_settings', unexpected_save)
    async def check():
        job = spec(jobs_root=str(tmp_path / 'jobs'))
        app = StyledApp()
        async with app.run_test(size=(120, 45)) as pilot:
            screen = AdvancedScreen(job)
            await app.push_screen(screen)
            await pilot.pause()
            for name in ('db_dir', 'shards_db_dir'):
                assert screen.query_one(f'#flag__{name}__0', Input).value == ''
            screen.action_save()
            await pilot.pause()
            assert job.flag_overrides == {}
    asyncio.run(check())


def test_submission_remembers_queue_without_submitting(site):
    default_queue = config.load_defaults()["dsub"]["queue"]
    JobStore().save_current_draft(spec())

    async def edit_queue(new_queue, expected_queue):
        app = Af3TuiApp()
        async with app.run_test(size=(120, 45)) as pilot:
            compose = app.screen
            compose.action_preview()
            await pilot.pause()
            assert isinstance(app.screen, PreviewScreen)
            assert app.screen.query_one("#af3_version", Select).value == "bh"
            app.screen.query_one("#dsub_queue", Input).value = new_queue
            assert await pilot.click("#btn_back")
            await pilot.pause()
            assert app.screen is compose
            compose.action_preview()
            await pilot.pause()
            assert app.screen.query_one("#dsub_queue", Input).value == expected_queue

    asyncio.run(edit_queue("  custom_queue  ", "custom_queue"))
    assert Af3TuiApp().job.dsub.queue == "custom_queue"
    asyncio.run(edit_queue("   ", "custom_queue"))
    assert Af3TuiApp().job.dsub.queue == "custom_queue"
    JobStore().save_current_draft(Af3TuiApp().job)
    asyncio.run(edit_queue(default_queue, default_queue))
    assert Af3TuiApp().job.dsub.queue == default_queue
