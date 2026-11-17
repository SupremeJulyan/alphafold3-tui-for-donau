"""Textual screen smoke tests for the Server-style composer and history."""

import asyncio
import json

from af3_tui.app import Af3TuiApp
from af3_tui.backend.dsub import SubmitResult
from af3_tui.backend.json_builder import build_af3_dict
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.store import JobStore
from af3_tui.path_input import PathAutocompleteInput
from af3_tui.screens.advanced import AdvancedScreen
from af3_tui.screens.history import HistoryScreen
from af3_tui.screens.preview import PreviewScreen
from textual.widgets import Checkbox, Input, ListView, Select, Static, TextArea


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


def test_more_button_opens_menu_without_selected_entity():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test(size=(120, 40)) as pilot:
            screen = app.screen
            more = screen.query_one("#btn_more")
            menu = screen.query_one("#more_menu")
            assert more.disabled is False
            assert menu.display is False

            screen.query_one("#main").scroll_to_widget(
                more, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            assert await pilot.click(more)
            await pilot.pause()
            assert menu.display is True
            option_ids = ("#btn_ptms", "#btn_custom_msa", "#btn_template_settings")
            assert all(screen.query_one(button_id).display for button_id in option_ids)
            assert all(screen.query_one(button_id).disabled for button_id in option_ids)
            assert screen.query_one("#btn_modifications").display is False
            assert screen.query_one("#btn_reverse_complement").display is False
            assert screen.query_one("#btn_delete").disabled is True

            screen._add_blank(EntityType.PROTEIN)
            screen.query_one("#ent_sequence", TextArea).text = "ACDE"
            assert screen._commit_selected_editor()
            assert all(not screen.query_one(button_id).disabled for button_id in option_ids)

            screen.query_one("#ent_type", Select).value = EntityType.DNA
            await pilot.pause()
            assert screen.query_one("#btn_modifications").display is True
            assert screen.query_one("#btn_reverse_complement").display is True
            assert screen.query_one("#btn_ptms").display is False
            assert screen.query_one("#btn_reverse_complement").disabled is True

            screen.query_one("#ent_type", Select).value = EntityType.RNA
            await pilot.pause()
            assert screen.query_one("#btn_modifications").display is True
            assert screen.query_one("#btn_reverse_complement").display is False

            for entity_type in (EntityType.LIGAND, EntityType.ION, EntityType.CCD_CODE):
                screen.query_one("#ent_type", Select).value = entity_type
                await pilot.pause()
                assert not screen.query_one("#btn_modifications").display
                assert not screen.query_one("#btn_reverse_complement").display
                assert not screen.query_one("#btn_ptms").display
                assert screen.query_one("#btn_delete").display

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


def test_upload_json_form_opens_cancels_and_imports_on_confirmation(tmp_path):
    json_path = tmp_path / "job.json"
    json_path.write_text(
        json.dumps(
            {
                "name": "imported",
                "modelSeeds": [1],
                "sequences": [{"protein": {"id": "A", "sequence": "ACDE"}}],
                "dialect": "alphafold3",
                "version": 1,
            }
        ),
        encoding="utf-8",
    )

    async def scenario():
        app = Af3TuiApp()
        async with app.run_test(size=(120, 40)) as pilot:
            screen = app.screen
            import_form = screen.query_one("#import_form")
            assert import_form.display is False

            await pilot.click("#btn_import")
            await pilot.pause()
            assert import_form.display is True
            await pilot.click("#btn_import_cancel")
            await pilot.pause()
            assert import_form.display is False
            assert app.job.entities == []

            await pilot.click("#btn_import")
            path_input = screen.query_one("#import_path", Input)
            assert isinstance(path_input, PathAutocompleteInput)
            path_input.value = str(json_path.with_name("job"))
            await pilot.pause()
            assert path_input._suggestion == str(json_path)
            await pilot.press("tab")
            assert path_input.value == str(json_path)
            path_input.value = str(json_path.with_name("job"))
            await pilot.pause()
            await pilot.press("right")
            assert path_input.value == str(json_path)
            await pilot.click("#btn_import_confirm")
            await pilot.pause()
            assert import_form.display is False
            assert app.job.name == "imported"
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
            assert editor.display is True
            assert screen.query_one("#empty_entities").display is True
            assert screen.query_one("#btn_remove").disabled is True

            screen.query_one("#ent_type", Select).value = EntityType.CCD_CODE
            screen.query_one("#ent_ccd_code", Input).value = "ATP"
            await pilot.click("#btn_add_entity")
            await pilot.pause()
            assert app.job.entities[0].entity_type == EntityType.CCD_CODE
            assert entity_list.display is True
            assert entity_list.region.width > 100
            assert editor.display is True
            assert editor.region.y > entity_list.region.y
            assert screen.query_one("#btn_remove").disabled is False

    asyncio.run(scenario())


def test_entity_fields_share_row_and_add_controls_append_one_entity():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test(size=(120, 60)) as pilot:
            screen = app.screen
            screen._add_blank(EntityType.PROTEIN)
            screen.query_one("#ent_sequence", TextArea).text = "ACDE"
            await pilot.pause()

            fields = [
                screen.query_one("#type_field"),
                screen.query_one("#copies_field"),
                screen.query_one("#sequence_field"),
            ]
            assert len({field.region.y for field in fields}) == 1
            assert fields[0].region.x < fields[1].region.x < fields[2].region.x
            assert len({field.region.height for field in fields}) == 1
            assert screen.query_one("#ent_sequence", TextArea).region.height == screen.query_one("#ent_type", Select).region.height
            assert screen.query_one("#editor").region.height <= fields[0].region.height + 4
            assert not list(screen.query("#new_entity_type_empty"))
            assert not list(screen.query("#btn_apply"))
            assert not list(screen.query("#editor_title"))
            assert not list(screen.query("#btn_add_editor"))
            assert not list(screen.query("#btn_fasta"))
            assert not list(screen.query("#btn_move_up"))
            assert not list(screen.query("#btn_move_down"))
            screen.query_one("#ent_type", Select).value = EntityType.ION
            await pilot.pause()
            ion_label = screen.query_one("#ion_label")
            assert ion_label.display
            assert ion_label.parent is screen.query_one("#sequence_field")
            assert screen.query_one("#entity_add").parent is screen.query_one("#editor_actions")
            assert screen.query_one("#entity_add").region.y > screen.query_one("#entity_fields").region.y

            screen.query_one("#ent_type", Select).value = EntityType.PROTEIN
            add_button = screen.query_one("#btn_add_entity")
            screen.query_one("#main").scroll_to_widget(
                add_button, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            assert 2 <= add_button.region.y
            assert add_button.region.y + add_button.region.height < screen.size.height - 1
            assert await pilot.click(add_button), (
                f"button={add_button.region}, editor={screen.query_one('#editor').region}, "
                f"fields={screen.query_one('#entity_fields').region}, "
                f"add_row={screen.query_one('#entity_add').region}"
            )
            await pilot.pause()
            assert len(app.job.entities) == 1
            assert screen.query_one("#ent_sequence", TextArea).text == ""
            screen.query_one("#ent_sequence", TextArea).text = "GGGG"
            screen.query_one("#main").scroll_to_widget(
                add_button, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            assert await pilot.click(add_button)
            await pilot.pause()
            assert len(app.job.entities) == 2
            assert app.job.entities[0].entity_type == EntityType.PROTEIN
            assert app.job.entities[1].sequence == "GGGG"

            screen._add_blank(EntityType.PROTEIN)
            assert len(app.job.entities) == 3
            remove_button = screen.query_one("#btn_remove")
            screen.query_one("#main").scroll_to_widget(
                remove_button, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            assert 2 <= remove_button.region.y
            assert remove_button.region.y + remove_button.region.height < screen.size.height - 1
            assert await pilot.click(remove_button)
            await pilot.pause()
            assert len(app.job.entities) == 2

    asyncio.run(scenario())


def test_advanced_upload_json_form_is_button_revealed():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test(size=(120, 40)) as pilot:
            advanced = AdvancedScreen(app.job)
            app.push_screen(advanced)
            await pilot.pause()
            assert advanced.query_one("#import_form").display is False
            assert not list(advanced.query("#msa_text"))

            button = advanced.query_one("#btn_import")
            advanced.query_one("#adv_body").scroll_to_widget(
                button, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            await pilot.click(button)
            await pilot.pause()
            assert advanced.query_one("#import_form").display is True
            assert isinstance(advanced.query_one("#import_path", Input), PathAutocompleteInput)
            cancel = advanced.query_one("#btn_import_cancel")
            advanced.query_one("#adv_body").scroll_to_widget(
                cancel, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            await pilot.click(cancel)
            await pilot.pause()
            assert advanced.query_one("#import_form").display is False

    asyncio.run(scenario())


def test_add_entity_clears_input_and_rejects_empty_sequence():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test(size=(120, 40)) as pilot:
            screen = app.screen
            button = screen.query_one("#btn_add_entity")
            screen.query_one("#main").scroll_to_widget(
                button, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            await pilot.click(button)
            await pilot.pause()
            assert app.job.entities == []

            sequence = screen.query_one("#ent_sequence", TextArea)
            sequence.text = "ACDE"
            screen.query_one("#main").scroll_to_widget(
                button, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            await pilot.click(button)
            await pilot.pause()
            assert [entity.sequence for entity in app.job.entities] == ["ACDE"]
            assert sequence.text == ""
            assert screen._selected == 0
            assert screen.query_one("#btn_more").disabled is False

            screen.query_one("#main").scroll_to_widget(
                button, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            await pilot.click(button)
            await pilot.pause()
            assert len(app.job.entities) == 1
            assert sequence.text == ""

    asyncio.run(scenario())


def test_nucleic_acid_modifications_and_dna_reverse_complement():
    async def scenario():
        app = Af3TuiApp()
        app.job.entities = [
            EntitySpec(entity_type=EntityType.DNA, sequence="AACG"),
            EntitySpec(entity_type=EntityType.RNA, sequence="AGCU"),
        ]
        async with app.run_test(size=(120, 40)) as pilot:
            screen = app.screen
            screen._selected = 0
            screen._load_editor(0)
            await pilot.click("#btn_more")
            await pilot.pause()
            assert screen.query_one("#btn_modifications").display
            assert screen.query_one("#btn_modifications").disabled is False
            assert screen.query_one("#btn_reverse_complement").display
            assert screen.query_one("#btn_reverse_complement").disabled is False
            assert not screen.query_one("#btn_ptms").display

            await pilot.click("#btn_reverse_complement")
            await pilot.pause()
            assert screen.query_one("#ent_sequence", TextArea).text == "CGTT"
            await pilot.click("#btn_modifications")
            await pilot.pause()
            editor = app.screen
            editor.query_one("#na_mod_code", Input).value = "5mc"
            editor.query_one("#na_mod_position", Input).value = "2"
            await pilot.click("#add_na_mod")
            await pilot.click("#save_na_mod")
            await pilot.pause()

            screen._selected = 1
            screen._load_editor(1)
            await pilot.click("#btn_more")
            await pilot.pause()
            assert screen.query_one("#btn_modifications").display
            assert not screen.query_one("#btn_reverse_complement").display
            await pilot.click("#btn_modifications")
            await pilot.pause()
            editor = app.screen
            editor.query_one("#na_mod_code", Input).value = "2mg"
            editor.query_one("#na_mod_position", Input).value = "1"
            await pilot.click("#add_na_mod")
            await pilot.click("#save_na_mod")
            await pilot.pause()

            data = build_af3_dict(app.job)["sequences"]
            assert data[0]["dna"]["modifications"] == [
                {"modificationType": "5MC", "basePosition": 2}
            ]
            assert data[0]["dna"]["sequence"] == "CGTT"
            assert data[1]["rna"]["modifications"] == [
                {"modificationType": "2MG", "basePosition": 1}
            ]

    asyncio.run(scenario())


def test_custom_msa_editor_is_entity_scoped_and_advanced_has_no_msa():
    async def scenario():
        app = Af3TuiApp()
        app.job.entities = [EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")]
        async with app.run_test(size=(120, 40)) as pilot:
            composer = app.screen
            composer._selected = 0
            composer._load_editor(0)
            await pilot.click("#btn_more")
            await pilot.click("#btn_custom_msa")
            await pilot.pause()
            msa = app.screen
            msa.query_one("#unpaired_msa", TextArea).text = ">query\nACDE\n"
            await pilot.click("#save_msa")
            await pilot.pause()
            assert app.job.entities[0].unpaired_msa == ">query\nACDE\n"
            assert app.job.entities[0].paired_msa == ""
            assert app.job.effective_run_data_pipeline is False
            assert composer._commit_selected_editor()
            protein = build_af3_dict(app.job)["sequences"][0]["protein"]
            assert protein["unpairedMsa"] == ">query\nACDE\n"
            assert protein["pairedMsa"] == ""

            advanced = AdvancedScreen(app.job)
            app.push_screen(advanced)
            await pilot.pause()
            assert not list(advanced.query("#msa_text"))

    asyncio.run(scenario())


def test_ptm_editor_saves_one_based_positions_to_af3_json():
    async def scenario():
        app = Af3TuiApp()
        app.job.entities = [EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")]
        async with app.run_test(size=(120, 40)) as pilot:
            composer = app.screen
            composer._selected = 0
            composer._load_editor(0)
            await pilot.click("#btn_more")
            await pilot.click("#btn_ptms")
            await pilot.pause()
            editor = app.screen
            editor.query_one("#ptm_code", Input).value = "sep"
            editor.query_one("#ptm_position", Input).value = "2"
            await pilot.click("#add_ptm")
            assert len(editor.modifications) == 1
            await pilot.click("#save_ptm")
            await pilot.pause()
            assert composer._commit_selected_editor()
            protein = build_af3_dict(app.job)["sequences"][0]["protein"]
            assert protein["modifications"] == [{"ptmType": "SEP", "ptmPosition": 2}]

    asyncio.run(scenario())


def test_template_editor_uploads_path_and_serializes_indices(tmp_path):
    template_path = tmp_path / "template.cif"
    template_path.write_text("data_template\n", encoding="utf-8")

    async def scenario():
        app = Af3TuiApp()
        app.job.entities = [EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")]
        async with app.run_test(size=(120, 40)) as pilot:
            composer = app.screen
            composer._selected = 0
            composer._load_editor(0)
            await pilot.click("#btn_more")
            await pilot.click("#btn_template_settings")
            await pilot.pause()
            editor = app.screen
            assert editor.query_one("#template_path_form").display is False
            await pilot.click("#auto_templates")
            await pilot.click("#btn_upload_template")
            await pilot.pause()
            assert editor.query_one("#template_path_form").display is True
            editor.query_one("#template_path", Input).value = str(template_path)
            editor.query_one("#query_indices", Input).value = "0,2"
            editor.query_one("#template_indices", Input).value = "3,5"
            add_template = editor.query_one("#add_template")
            editor.query_one("#dialog").scroll_to_widget(
                add_template, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            add_template.focus()
            await pilot.press("enter")
            await pilot.pause()
            assert len(editor.templates) == 1
            save_templates = editor.query_one("#save_templates")
            editor.query_one("#dialog").scroll_to_widget(
                save_templates, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            await pilot.click(save_templates)
            await pilot.pause()
            assert composer._commit_selected_editor()
            data = build_af3_dict(app.job)
            assert data["version"] == 2
            protein = data["sequences"][0]["protein"]
            assert protein["templates"] == [
                {
                    "queryIndices": [0, 2],
                    "templateIndices": [3, 5],
                    "mmcifPath": str(template_path),
                }
            ]

    asyncio.run(scenario())


def test_advanced_pipeline_checkbox_toggles_and_saves_override():
    async def scenario():
        app = Af3TuiApp()
        app.job.entities = [
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")
        ]
        async with app.run_test(size=(120, 40)) as pilot:
            advanced = AdvancedScreen(app.job)
            app.push_screen(advanced)
            await pilot.pause()
            checkbox = advanced.query_one("#run_pipeline", Checkbox)
            assert checkbox.value is True

            await pilot.click("#run_pipeline")
            await pilot.pause()
            assert checkbox.value is False

            checkbox.focus()
            await pilot.press("enter")
            await pilot.pause()
            assert checkbox.value is True

            await pilot.press("space")
            await pilot.pause()
            assert checkbox.value is False

            advanced._apply()
            assert app.job.run_data_pipeline is False
            assert app.job.effective_run_data_pipeline is False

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
            assert app.job.model_seeds == []

    asyncio.run(scenario())


def test_preview_shows_only_submission_settings_with_auto_seed_by_default():
    async def scenario():
        app = Af3TuiApp()
        app.job.entities = [
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")
        ]
        async with app.run_test(size=(80, 16)) as pilot:
            app.push_screen(PreviewScreen(app.job))
            await pilot.pause()
            screen = app.screen

            assert screen.query_one("#job_name", Input).value == "af3_job"
            seed_input = screen.query_one("#model_seed", Input)
            assert seed_input.value == ""
            assert seed_input.placeholder == "Auto"
            assert app.job.model_seeds == []
            for widget_id in ("#title", "#summary", "#json_preview", "#script_preview"):
                assert not list(screen.query(widget_id))
            assert screen._apply_submission_fields()
            assert app.job.model_seeds == []

    asyncio.run(scenario())


def test_advanced_screen_edits_jobs_directory(tmp_path):
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test() as pilot:
            advanced = AdvancedScreen(app.job)
            app.push_screen(advanced)
            await pilot.pause()
            assert advanced.query_one("#jobs_root", Input).value

            custom_root = tmp_path / "custom_jobs"
            advanced.query_one("#jobs_root", Input).value = str(custom_root)
            advanced._apply()
            assert app.job.jobs_root == str(custom_root)

    asyncio.run(scenario())


def test_advanced_screen_does_not_edit_model_seeds():
    async def scenario():
        app = Af3TuiApp()
        app.job.model_seeds = [7, 9]
        async with app.run_test() as pilot:
            advanced = AdvancedScreen(app.job)
            app.push_screen(advanced)
            await pilot.pause()
            assert not list(advanced.query("#seeds"))
            advanced._apply()
            assert app.job.model_seeds == [7, 9]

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
            history.query_one("#job_list", ListView).index = 0
            await pilot.pause()
            assert history._selected_id == "example-example_protein_ligand"
            history._page = 1
            history.action_previous_page()
            assert history._page == 0

    asyncio.run(scenario())


def test_history_details_show_log_tail_output_and_runtime(tmp_path, monkeypatch):
    store = JobStore(root=tmp_path)
    failed_job = JobSpec(
        name="failed-job",
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
    )
    failed_dir = store.save_draft(failed_job)
    store.update_status(
        failed_dir,
        "failed",
        dsub_job_id="54321",
        extra={
            "spec": {"dsub": {"stdout": "af3_out_%J.log"}},
            "job_wallclock_duration": 242,
        },
    )
    (failed_dir / "af3_out_54321.log").write_text(
        "\n".join(f"line {i}" for i in range(12)), encoding="utf-8"
    )

    completed_job = JobSpec(
        name="completed-job",
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
    )
    completed_dir = store.save_draft(completed_job)
    store.update_status(
        completed_dir,
        "completed",
        dsub_job_id="54322",
        extra={
            "paths": {"output": "/data/af3/completed-job/output"},
            "job_wallclock_duration": 75,
        },
    )
    monkeypatch.setattr(
        "af3_tui.screens.history.JobStore", lambda: JobStore(root=tmp_path)
    )

    async def scenario():
        app = Af3TuiApp()
        async with app.run_test() as pilot:
            history = HistoryScreen(app.job)
            app.push_screen(history)
            await pilot.pause()

            failed_meta = store.read_meta(failed_dir)
            row = history._row_label(failed_meta)
            assert "failed-job" in row
            assert "54321" in row
            assert "Failed" in row
            assert "00:04:02" in row

            history._render_detail(failed_meta)
            detail = str(history.query_one("#detail", Static).render())
            assert "line 2" in detail
            assert "line 11" in detail
            assert "line 1\n" not in detail

            history._render_detail(store.read_meta(completed_dir))
            detail = str(history.query_one("#detail", Static).render())
            assert "/data/af3/completed-job/output" in detail

    asyncio.run(scenario())


def test_successful_submit_returns_to_history(tmp_path, monkeypatch):
    submitted_settings = []

    def fake_submit(self, spec, *, dry_run=False):
        submitted_settings.append((spec.name, list(spec.model_seeds)))
        return SubmitResult(
            ok=True,
            job_dir=tmp_path,
            dsub_job_id="54321",
            message="submitted",
            dry_run=dry_run,
        )

    monkeypatch.setattr("af3_tui.screens.preview.DsubSubmitter.submit", fake_submit)

    async def scenario():
        app = Af3TuiApp()
        app.job.jobs_root = str(tmp_path)
        app.job.entities = [
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")
        ]
        async with app.run_test() as pilot:
            app.push_screen(PreviewScreen(app.job))
            await pilot.pause()
            app.screen.query_one("#job_name", Input).value = "Submitted job"
            app.screen.query_one("#model_seed", Input).value = "17"
            app.screen._do_submit(dry_run=False)
            await pilot.pause()
            assert isinstance(app.screen, HistoryScreen)
            assert submitted_settings == [("Submitted_job", [17])]

    asyncio.run(scenario())
