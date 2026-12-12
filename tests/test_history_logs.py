from pathlib import Path

from af3_tui.backend.models import JobSpec
from af3_tui.screens.history import HistoryScreen, tr


def test_bh_history_reads_launcher_stdout(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    screen = HistoryScreen(JobSpec(jobs_root=str(tmp_path / "tui-jobs")))
    log_root = tmp_path / "jobs" / "lx-run"
    request_dir = log_root / "request-test"
    request_dir.mkdir(parents=True)
    (log_root / "2290114").symlink_to(request_dir.name, target_is_directory=True)
    meta = {
        "job_id": "local-job",
        "dsub_job_id": "2290114",
        "spec": {"af3_version": "bh", "dsub": {"stdout": "af3_out_%J.log"}},
    }

    assert screen._log_text(meta, "in_progress") == tr("Waiting for stdout log.")
    (request_dir / "stdout.log").write_text("BH job output\n", encoding="utf-8")
    assert screen._log_text(meta, "in_progress").endswith("BH job output")

    meta["spec"]["af3_version"] = "hw"
    assert screen._stdout_path(meta) == (
        screen.store.root / "local-job" / "af3_out_2290114.log"
    )


def test_bh_dsub_history_reads_configured_stdout(tmp_path):
    from af3_tui.backend.models import EntitySpec, EntityType

    spec = JobSpec(
        af3_version="bh", jobs_root=str(tmp_path),
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="AC")],
    )
    spec.dsub.stdout = "inference_%J.log"
    screen = HistoryScreen(spec)
    directory = screen.store.materialize(spec)
    screen.store.update_status(directory, "running", dsub_job_id="67890")
    meta = screen.store.list_jobs(summary_only=True)[0]
    log = directory / "inference_67890.log"
    assert screen._stdout_path(meta) == log
    log.write_text("BH inference running\n", encoding="utf-8")
    assert "BH inference running" in screen._log_text(meta, "in_progress")


def test_clone_reuses_completed_af3_data(tmp_path):
    from af3_tui.backend.json_builder import write_af3_json
    from af3_tui.backend.models import EntitySpec, EntityType

    spec = JobSpec(
        name="reuse",
        af3_version="bh",
        jobs_root=str(tmp_path),
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="AC")],
    )
    spec.dsub.queue = "original-queue"
    screen = HistoryScreen(spec)
    job_dir = screen.store.materialize(spec)
    meta = screen.store.update_status(job_dir, "completed")
    prepared = spec.model_copy(deep=True)
    prepared.entities[0].unpaired_msa = ">query\nAC\n"
    prepared.entities[0].paired_msa = ""
    prepared.entities[0].templates = []
    write_af3_json(prepared, job_dir / "output" / "reuse_data.json")

    cloned = screen._clone_spec(meta)
    assert cloned.entities[0].unpaired_msa == ">query\nAC\n"
    assert cloned.entities[0].paired_msa == ""
    assert cloned.entities[0].templates == []
    assert not cloned.inferred_run_data_pipeline
    assert cloned.af3_version == "bh"
    assert cloned.dsub.queue == "original-queue"

    for status in ("saved_draft", "running", "failed"):
        pending = screen._clone_spec({**meta, "status": status})
        assert pending.entities[0] == spec.entities[0]
        assert pending.inferred_run_data_pipeline

    inference_only = prepared.model_copy(deep=True)
    inference_only.entities[0].unpaired_msa = ">saved\nAC\n"
    reused = screen._clone_spec({**meta, "spec": inference_only.model_dump()})
    assert reused.entities[0] == inference_only.entities[0]

    (job_dir / "output" / "reuse_data.json").unlink()
    prep = screen.store.create_job_dir(spec)
    prep_output = prep / "output" / "reuse.json"
    screen.store.materialize(
        spec.model_copy(update={"run_inference": False}), job_dir=prep,
        prepared_output=prep_output,
    )
    write_af3_json(prepared, prep_output)
    screen.store.update_status(prep, "completed", dsub_job_id="12345")
    meta["preparation_dsub_job_id"] = "12345"
    assert not screen._clone_spec(meta).inferred_run_data_pipeline



def test_changed_search_sequence_discards_old_msa_and_templates(tmp_path):
    from af3_tui.backend.models import EntitySpec, EntityType
    from af3_tui.screens.compose import ComposeScreen

    entity = EntitySpec(
        entity_type=EntityType.PROTEIN, sequence="AC",
        unpaired_msa_path=str(tmp_path / "unpaired.a3m"),
        paired_msa="", templates=[],
    )
    compose = ComposeScreen(JobSpec(entities=[entity]))
    compose._selected = 0
    compose._adding_new_entity = False

    same = compose._existing_entity_options(EntityType.PROTEIN, "AC")
    assert same["unpaired_msa_path"] == entity.unpaired_msa_path
    assert same["paired_msa"] == ""
    assert same["templates"] == []
    assert compose._existing_entity_options(EntityType.PROTEIN, "AD") == {}
    assert compose._existing_entity_options(EntityType.RNA, "AC") == {}


def test_preview_reenables_search_after_editing_a_prepared_sequence(tmp_path):
    import asyncio

    from textual.app import App
    from textual.widgets import Switch, TextArea

    from af3_tui.backend.models import EntitySpec, EntityType
    from af3_tui.screens.compose import ComposeScreen
    from af3_tui.screens.preview import PreviewScreen

    async def check_preview():
        prepared = EntitySpec(
            entity_type=EntityType.PROTEIN, sequence="ACDE",
            unpaired_msa=">query\nACDE\n", paired_msa="", templates=[],
        )
        spec = JobSpec(
            jobs_root=str(tmp_path),
            entities=[prepared, prepared.model_copy(deep=True)],
        )
        app = App()
        compose = ComposeScreen(spec)
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(compose)
            compose.load_spec(spec)
            compose.query_one("#ent_sequence", TextArea).text = "ADDE"
            compose.action_preview()
            await pilot.pause()
            preview = app.screen
            assert isinstance(preview, PreviewScreen)
            assert preview.query_one("#sharded_search", Switch).value
            assert preview.job.inferred_run_data_pipeline
            changed, unchanged = preview.job.entities
            assert changed.sequence == "ADDE"
            assert changed.unpaired_msa is None
            assert changed.paired_msa is None
            assert changed.templates is None
            assert unchanged.model_dump(exclude={"ids"}) == prepared.model_dump(exclude={"ids"})
            assert compose.job.entities[0] == prepared

            await app.pop_screen()
            compose.query_one("#ent_sequence", TextArea).text = "ACDE"
            compose.action_preview()
            await pilot.pause()
            restored_preview = app.screen
            assert isinstance(restored_preview, PreviewScreen)
            assert not list(restored_preview.query("#sharded_search"))
            assert restored_preview._apply_submission_fields()
            assert restored_preview.job.use_sharded_search
            assert not restored_preview.job.inferred_run_data_pipeline
            assert restored_preview.job.entities[0] == prepared

    asyncio.run(check_preview())


def test_submit_checks_every_prepared_query_after_reopening_draft(tmp_path):
    import json

    from af3_tui.backend.dsub import DsubSubmitter
    from af3_tui.backend.models import EntitySpec, EntityType
    from af3_tui.backend.store import JobStore

    store = JobStore(root=tmp_path)
    protein = EntitySpec(
        entity_type=EntityType.PROTEIN, sequence="ACDE",
        unpaired_msa=">query\nACDE\n", paired_msa="", templates=[],
        prepared_search_query=(EntityType.PROTEIN, "ACDE"),
    )
    rna = EntitySpec(
        entity_type=EntityType.RNA, sequence="ACGU", unpaired_msa=">query\nACGU\n",
        prepared_search_query=(EntityType.RNA, "ACGU"),
    )
    draft = store.save_draft(JobSpec(entities=[protein, rna, rna.model_copy(deep=True)]))
    spec = JobSpec.model_validate(store.read_meta(draft)["spec"])
    spec.entities[0].sequence = "ADDE"
    spec.entities[1].sequence = "ACGA"

    result = DsubSubmitter(store).submit(spec, dry_run=True)

    assert result.ok
    data = json.loads((result.job_dir / "input" / "af3-job.json").read_text())
    changed_protein, changed_rna, unchanged_rna = data["sequences"]
    assert "unpairedMsa" not in changed_protein["protein"]
    assert "pairedMsa" not in changed_protein["protein"]
    assert "templates" not in changed_protein["protein"]
    assert "unpairedMsa" not in changed_rna["rna"]
    assert unchanged_rna["rna"]["unpairedMsa"] == rna.unpaired_msa
    assert "run_data_pipline_from_shards.py" in (result.job_dir / "job_run.sh").read_text()


def test_history_filters_snapshot_without_reloading_metadata(tmp_path, monkeypatch):
    import asyncio

    from textual.app import App
    from textual.widgets import Input

    async def check_history():
        screen = HistoryScreen(JobSpec(jobs_root=str(tmp_path)))
        for name in ("alpha", "beta", "deleted"):
            directory = screen.store.save_draft(JobSpec(name=name))
            if name == "deleted":
                screen.store.delete_job(directory.name)

        reads = []
        read_meta = screen.store.read_meta

        def record_read(directory):
            reads.append(directory)
            return read_meta(directory)

        monkeypatch.setattr(screen.store, "read_meta", record_read)
        first = screen.store.list_jobs(summary_only=True)
        assert {row["name"] for row in first} == {"alpha", "beta"}
        assert all("entities" not in row["spec"] for row in first)
        assert len(reads) == 3

        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(screen)
            await app.workers.wait_for_complete()
            assert {row["name"] for row in screen._metas} == {"alpha", "beta"}
            search = screen.query_one("#history_search", Input)
            search.value = "alpha"
            await pilot.pause()
            assert [row["name"] for row in screen._metas] == ["alpha"]
            search.value = ""
            await pilot.pause()
            assert {row["name"] for row in screen._metas} == {"alpha", "beta"}

        assert len(reads) == 3

    asyncio.run(check_history())


def test_moving_and_deleting_entities_updates_current_draft_immediately(tmp_path):
    import asyncio

    from textual.app import App

    from af3_tui.backend.models import EntitySpec, EntityType
    from af3_tui.backend.store import JobStore
    from af3_tui.screens.compose import ComposeScreen

    async def check_draft():
        store = JobStore(root=tmp_path)
        spec = JobSpec(
            jobs_root=str(tmp_path),
            entities=[
                EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE"),
                EntitySpec(entity_type=EntityType.RNA, sequence="ACGU"),
            ],
        )
        store.save_current_draft(spec)
        app = App()
        async with app.run_test(size=(120, 45)):
            compose = ComposeScreen(spec)
            await app.push_screen(compose)
            compose.action_move_entity_down()
            assert [item.sequence for item in store.load_current_draft().entities] == ["ACGU", "ACDE"]
            compose.action_move_entity_up()
            assert [item.sequence for item in store.load_current_draft().entities] == ["ACDE", "ACGU"]
            compose.action_delete_current()
            assert [item.sequence for item in store.load_current_draft().entities] == ["ACGU"]
            compose.action_delete_current()
            assert store.load_current_draft().entities == []

    asyncio.run(check_draft())


def test_confirmed_entity_options_are_saved_in_current_draft(tmp_path):
    import asyncio

    from textual.app import App
    from textual.widgets import Input

    from af3_tui.backend.models import EntitySpec, EntityType
    from af3_tui.backend.store import JobStore
    from af3_tui.screens.compose import ComposeScreen
    from af3_tui.screens.entity_options import CustomMsaEditorScreen

    async def check_options():
        store = JobStore(root=tmp_path)
        msa_path = tmp_path / "unpaired.a3m"
        msa_path.write_text(">query\nACDE\n", encoding="utf-8")
        spec = JobSpec(
            jobs_root=str(tmp_path),
            entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
        )
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            compose = ComposeScreen(spec)
            await app.push_screen(compose)
            entity = compose.job.entities[0]
            compose._open_entity_editor("custom-msa", CustomMsaEditorScreen, entity)
            await pilot.pause()
            modal = app.screen
            await pilot.click("#msa_upload")
            modal.query_one("#msa_unpaired_path", Input).value = str(msa_path)
            modal.action_save_changes()
            await pilot.pause()
            saved = store.load_current_draft().entities[0]
            assert saved.unpaired_msa == ">query\nACDE\n"
            assert saved.unpaired_msa_path == str(msa_path)

            compose._open_entity_editor("custom-msa", CustomMsaEditorScreen, entity)
            await pilot.pause()
            app.screen.query_one("#msa_unpaired_path", Input).value = ""
            await pilot.click("#cancel_msa")
            assert store.load_current_draft().entities[0] == saved

            compose._clear_current_options()
            assert not store.load_current_draft().entities[0].has_unpaired_msa

    asyncio.run(check_options())


def test_preview_queue_survives_restart_and_config_sync(tmp_path, monkeypatch):
    import asyncio
    from shutil import copytree

    from textual.widgets import Input

    from af3_tui.app import Af3TuiApp
    from af3_tui.backend import config
    from af3_tui.backend.dsub import DsubSubmitter, SubmitResult
    from af3_tui.backend.models import EntitySpec, EntityType
    from af3_tui.backend.store import JobStore

    source = tmp_path / "project" / "config"
    copytree(config.config_dir(), source)
    monkeypatch.setattr(config, "config_dir", lambda: source)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    store = JobStore()
    draft = JobSpec(entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")])
    draft.dsub.queue = "old-queue"
    draft.flag_overrides["max_template_date"] = "2020-01-01"
    store.save_current_draft(draft)

    def submit(self, spec, **kwargs):
        assert spec.dsub.queue == "remember-this-queue"
        return SubmitResult(False, tmp_path, None, "simulated failure")

    monkeypatch.setattr(DsubSubmitter, "submit", submit)

    async def check_queue():
        app = Af3TuiApp()
        async with app.run_test(size=(120, 45)) as pilot:
            compose = app.screen
            compose.action_preview()
            await pilot.pause()
            app.screen.query_one("#dsub_queue", Input).value = "remember-this-queue"
            app.screen.action_submit()
            await app.workers.wait_for_complete()
            assert compose.job.dsub.queue == "remember-this-queue"
            await app.pop_screen()
            compose.action_preview()
            await pilot.pause()
            assert app.screen.query_one("#dsub_queue", Input).value == "remember-this-queue"
            await app.pop_screen()
            compose.action_advanced()
            await pilot.pause()
            app.screen.action_save()
            await pilot.pause()
            assert app.screen is compose
            assert "flag_overrides" not in config.load_yaml(config.user_settings_path())
            assert compose.job.flag_overrides["max_template_date"] == "2020-01-01"

        app_config = source / "app.yaml"
        app_config.write_text(app_config.read_text() + "\n# updated config\n")
        restarted = Af3TuiApp()
        assert restarted.job.entities == draft.entities
        assert restarted.job.dsub.queue == "remember-this-queue"
        assert config.load_yaml(config.user_settings_path())["dsub"]["queue"] == "remember-this-queue"

    try:
        asyncio.run(check_queue())
    finally:
        config.reload_config()


def test_active_logs_refresh_only_selected_job(tmp_path, monkeypatch):
    import asyncio
    from textual.app import App
    from textual.widgets import TextArea

    async def check():
        screen = HistoryScreen(JobSpec(jobs_root=str(tmp_path)))
        for name in ("alpha", "beta"):
            spec = JobSpec(name=name, af3_version="hw")
            spec.dsub.stdout = "out.log"
            directory = screen.store.save_draft(spec)
            screen.store.update_status(directory, "running")
            (directory / "out.log").write_text(name + " initial")
        sync_requests = []
        monkeypatch.setattr(screen, "_sync_donau_statuses", lambda **kw: sync_requests.append(kw))
        reads = []
        original = screen._tail_file

        def read_log(path, **kwargs):
            reads.append(path)
            return original(path, **kwargs)

        monkeypatch.setattr(screen, "_tail_file", read_log)
        app = App()
        async with app.run_test(size=(120, 45)) as pilot:
            await app.push_screen(screen)
            await app.workers.wait_for_complete()
            await pilot.pause()
            screen._select_index(0)
            await app.workers.wait_for_complete()
            selected = screen._selected_meta()
            path = screen._stdout_path(selected)
            assert all(item == path for item in reads)
            assert "initial" in screen.query_one("#detail", TextArea).text
            path.write_text("updated log")
            count = len(reads)
            screen._status_sync_finished(True, [])
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert len(reads) == count
            assert sync_requests == [{}]
            assert await pilot.click("#btn_refresh")
            await app.workers.wait_for_complete()
            await pilot.pause()
            assert sync_requests[-1] == {"recover": True}
            assert "updated log" in screen.query_one("#detail", TextArea).text
            screen._select_index(1)
            await app.workers.wait_for_complete()
            assert reads[-1] == screen._stdout_path(screen._selected_meta())
            assert "updated log" not in screen.query_one("#detail", TextArea).text

    asyncio.run(check())


def test_bh_search_reads_hidden_preparation_stdout(tmp_path, monkeypatch):
    import asyncio

    async def check():
        monkeypatch.setattr(Path, "home", lambda: tmp_path)
        screen = HistoryScreen(JobSpec(jobs_root=str(tmp_path / "tui-jobs")))
        preparation = JobSpec(name="search", af3_version="bh", run_inference=False)
        preparation.dsub.stdout = "af3_out_%J.log"
        directory = screen.store.save_draft(preparation)
        screen.store.update_status(directory, "running", dsub_job_id="12345",
                                   extra={"hidden_from_history": True})
        log = directory / "af3_out_12345.log"
        log.write_text("MSA search running\n", encoding="utf-8")
        meta = {
            "job_id": "bh-main", "preparation_dsub_job_id": "12345",
            "spec": {"af3_version": "bh", "run_inference": True},
        }
        assert screen._stdout_path(meta) == log
        assert screen._stdout_path({**meta, "submission_method": "dsub"}) == log
        assert "MSA search running" in screen._log_text(meta, "in_progress")
        meta["dsub_job_id"] = "67890"
        assert screen._stdout_path(meta) == tmp_path / "jobs" / "lx-run" / "67890" / "stdout.log"

    asyncio.run(check())
