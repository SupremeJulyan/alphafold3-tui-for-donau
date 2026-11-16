"""Textual screen smoke tests for the Server-style composer and history."""

import asyncio
import json

from af3_tui.app import Af3TuiApp
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.store import JobStore
from af3_tui.screens.history import HistoryScreen
from af3_tui.screens.preview import PreviewScreen
from textual.widgets import Input, Select, TextArea


def test_entity_type_switches_editor_fields():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test() as pilot:
            screen = app.screen
            entity_type = screen.query_one("#ent_type", Select)
            entity_type.value = EntityType.CCD_CODE
            await pilot.pause()

            assert screen.query_one("#ent_sequence", TextArea).display is False
            ccd_input = screen.query_one("#ent_ccd_code", Input)
            assert ccd_input.display is True
            ccd_input.value = "ATP"
            screen.query_one("#ent_copies", Input).value = "2"
            entity = screen._read_editor()
            assert entity.entity_type == EntityType.CCD_CODE
            assert entity.ccd_code == "ATP"
            assert entity.copies == 2

            entity_type.value = EntityType.DNA
            await pilot.pause()
            assert screen.query_one("#ent_sequence", TextArea).display is True
            assert ccd_input.display is False

    asyncio.run(scenario())


def test_unsaved_entity_edits_are_committed():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test():
            screen = app.screen
            screen._add_blank(EntityType.PROTEIN)
            screen.query_one("#ent_sequence", TextArea).text = "ACDE"
            assert screen._commit_selected_editor()
            assert app.job.entities[0].sequence == "ACDE"

    asyncio.run(scenario())


def test_composer_uses_full_width_vertical_layout():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test(size=(120, 40)) as pilot:
            screen = app.screen
            await pilot.pause()
            entity_list = screen.query_one("#entity_list")
            editor = screen.query_one("#editor")
            assert entity_list.display is False
            assert editor.display is False
            assert screen.query_one("#empty_entities").display is True

            screen.query_one("#new_entity_type", Select).value = EntityType.CCD_CODE
            await pilot.click("#btn_add_entity")
            await pilot.pause()
            assert app.job.entities[0].entity_type == EntityType.CCD_CODE
            assert entity_list.display is True
            assert entity_list.region.width > 100
            assert editor.display is True
            assert editor.region.y > entity_list.region.y

    asyncio.run(scenario())


def test_empty_job_preview_stays_in_composer():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test() as pilot:
            screen = app.screen
            await pilot.press("p")
            await pilot.pause()
            assert app.screen is screen

    asyncio.run(scenario())


def test_blank_entity_preview_stays_in_composer():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test() as pilot:
            screen = app.screen
            screen._add_blank(EntityType.PROTEIN)
            await pilot.press("p")
            await pilot.pause()
            assert app.screen is screen
            assert app.job.entities[0].sequence == ""

    asyncio.run(scenario())



def test_valid_entity_opens_preview():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test() as pilot:
            screen = app.screen
            screen._add_blank(EntityType.PROTEIN)
            screen.query_one("#ent_sequence", TextArea).text = "ACDE"
            await pilot.press("p")
            await pilot.pause()
            assert app.screen.__class__.__name__ == "PreviewScreen"
            assert len(app.job.entities) == 1

    asyncio.run(scenario())


def test_preview_actions_remain_visible_on_short_terminal():
    async def scenario():
        app = Af3TuiApp()
        app.job.entities = [
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDEFGHIK")
        ]
        async with app.run_test(size=(80, 16)) as pilot:
            app.push_screen(PreviewScreen(app.job))
            await pilot.pause()
            for button_id in ("#btn_back", "#btn_dry", "#btn_submit"):
                button = app.screen.query_one(button_id)
                assert button.display
                assert button.region.x >= 0
                assert button.region.x + button.region.width <= app.size.width
                assert button.region.y + button.region.height <= app.size.height - 1

    asyncio.run(scenario())


def test_history_refreshes_and_filters_donau_status(tmp_path, monkeypatch):
    store = JobStore(root=tmp_path)
    job = JobSpec(
        name="submitted",
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
    )
    job_dir = store.save_draft(job)
    store.update_status(job_dir, "submitted", dsub_job_id="54321")
    monkeypatch.setattr(
        "af3_tui.screens.history.JobStore", lambda: JobStore(root=tmp_path)
    )
    monkeypatch.setattr(
        "af3_tui.backend.dsub.subprocess.run",
        lambda *args, **kwargs: type(
            "Result",
            (),
            {
                "returncode": 0,
                "stdout": json.dumps(
                    {
                        "data": {"successData": [{"jobId": "54321", "state": "FAILED"}]},
                        "errorData": {},
                    }
                ),
                "stderr": "",
            },
        )(),
    )

    async def scenario():
        app = Af3TuiApp()
        async with app.run_test() as pilot:
            history = HistoryScreen(app.job)
            app.push_screen(history)
            await pilot.pause()
            refreshed = history.store.read_meta(job_dir)
            assert refreshed["status"] == "failed"
            assert refreshed["donau_state"] == "FAILED"

            history.query_one("#history_status", Select).value = "failed"
            await pilot.pause()
            assert len(history._metas) == 1
            assert history._metas[0]["job_id"] == job_dir.name

    asyncio.run(scenario())


def test_history_filters_examples(tmp_path, monkeypatch):
    monkeypatch.setattr(
        "af3_tui.screens.history.JobStore", lambda: JobStore(root=tmp_path)
    )

    async def scenario():
        app = Af3TuiApp()
        async with app.run_test() as pilot:
            history = HistoryScreen(app.job)
            app.push_screen(history)
            await pilot.pause()
            status = history.query_one("#history_status", Select)
            status.value = "examples"
            await pilot.pause()
            assert len(history._metas) == 2

            history.query_one("#history_search", Input).value = "ligand"
            await pilot.pause()
            assert len(history._metas) == 1

    asyncio.run(scenario())
