"""Textual screen smoke tests for the Server-style composer and history."""

import asyncio
import json
import re
import threading
from types import SimpleNamespace

from af3_tui.app import Af3TuiApp
from af3_tui.backend.dsub import SubmitResult
from af3_tui.backend.exporter import export_server_archive
from af3_tui.backend.json_builder import build_af3_dict
from af3_tui.backend.models import EntitySpec, EntityType, JobSpec
from af3_tui.backend.store import JobStore
from af3_tui.path_input import PathAutocompleteInput
from af3_tui.screens.advanced import AdvancedScreen
from af3_tui.screens.compose import BulkSubmitConfirmScreen, ComposeScreen
from af3_tui.screens.entity_options import (
    CustomMsaEditorScreen,
    NucleicAcidModificationEditorScreen,
    PtmEditorScreen,
    TemplateSettingsScreen,
)
from af3_tui.screens.history import (
    DeleteJobConfirmScreen,
    HistoryScreen,
    RenameJobScreen,
)
from af3_tui.screens.preview import PreviewScreen
from textual.widgets import (
    Button,
    Checkbox,
    DataTable,
    Input,
    Label,
    ListView,
    RadioSet,
    Select,
    Static,
    Switch,
    TextArea,
)


def test_unset_entity_type_falls_back_to_protein():
    unset = getattr(Select, "NULL", getattr(Select, "BLANK", object()))
    select = SimpleNamespace(value=unset)
    screen = SimpleNamespace(query_one=lambda *_: select)
    assert ComposeScreen._editor_entity_type(screen) is EntityType.PROTEIN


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


def test_more_menu_requires_a_selected_entity():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test(size=(120, 40)) as pilot:
            screen = app.screen
            more = screen.query_one("#btn_more")
            menu = screen.query_one("#more_menu")
            assert more.display is False
            assert menu.styles.visibility == "hidden"

            await pilot.click("#btn_add_entity")
            await pilot.pause()
            assert more.display is True
            screen.query_one("#main").scroll_to_widget(
                more, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            assert await pilot.click(more)
            await pilot.pause()
            assert menu.styles.visibility == "visible"
            option_ids = ("#btn_ptms", "#btn_custom_msa", "#btn_template_settings")
            assert all(screen.query_one(button_id).display for button_id in option_ids)
            assert all(screen.query_one(button_id).disabled for button_id in option_ids)
            assert screen.query_one("#btn_modifications").display is False
            assert screen.query_one("#btn_reverse_complement").display is False
            assert screen.query_one("#btn_delete").disabled is False

            screen.query_one("#ent_sequence", TextArea).text = "ACDE"
            assert screen._commit_selected_editor()
            await pilot.pause()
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


def test_upload_json_form_opens_cancels_and_imports_on_confirmation(tmp_path, monkeypatch):
    submitted = []

    def fake_submit(self, spec, *, dry_run=False):
        submitted.append(spec.name)
        return SubmitResult(
            ok=True,
            job_dir=tmp_path,
            dsub_job_id="12345",
            message="submitted",
            dry_run=dry_run,
        )

    monkeypatch.setattr("af3_tui.screens.compose.DsubSubmitter.submit", fake_submit)
    jobs_root = tmp_path / "jobs"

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
            app.job.jobs_root = str(jobs_root)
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
            drafts = [json.loads(path.read_text()) for path in jobs_root.glob("*/meta.json")]
            assert [(draft["name"], draft["status"]) for draft in drafts] == [
                ("imported", "saved_draft")
            ]
            # Bulk import validates and waits for a confirmation before submitting.
            assert import_form.display is True
            assert str(screen.query_one("#import_status", Static).render()) == "1 jobs to process"
            save_button = screen.query_one("#btn_import_save")
            assert save_button.disabled is False
            assert str(save_button.label) == "Submit 1 job"

            await pilot.click("#btn_import_save")
            await pilot.pause()
            assert isinstance(app.screen, BulkSubmitConfirmScreen)
            await pilot.click("#btn_bulk_cancel")
            await pilot.pause()
            assert import_form.display is True
            assert submitted == []

            await pilot.click("#btn_import_save")
            await pilot.pause()
            await pilot.click("#btn_bulk_submit")
            await pilot.pause()
            assert submitted == ["imported"]
            results = str(screen.query_one("#import_results", Static).render())
            assert "Submitted 1 of 1 jobs" in results
            assert "1. imported — submitted (job 12345)" in results
            assert screen.query_one("#import_results").display is True
            assert screen.query_one("#btn_import_save").disabled is True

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

            await pilot.click("#btn_add_entity")
            await pilot.pause()
            assert editor.display is True
            assert screen.query_one("#empty_entities").display is False
            assert screen.query_one("#btn_delete", Button).disabled is False
            assert screen.query_one("#btn_save_draft", Button).disabled is True
            assert screen.query_one("#btn_preview", Button).disabled is True

            screen.query_one("#ent_type", Select).value = EntityType.CCD_CODE
            screen.query_one("#ent_ccd_code", Input).value = "ZZZZ"
            await pilot.pause()
            assert screen.query_one("#btn_save_draft", Button).disabled is True
            assert screen.query_one("#btn_preview", Button).disabled is True

            screen.query_one("#ent_ccd_code", Input).value = "ATP"
            await pilot.pause()
            assert screen.query_one("#btn_preview", Button).disabled is False
            await pilot.click("#btn_add_entity")
            await pilot.pause()
            assert app.job.entities[0].entity_type == EntityType.CCD_CODE
            assert entity_list.display is True
            assert entity_list.region.width > 100
            assert editor.display is True
            assert editor.region.y > entity_list.region.y
            assert not list(screen.query("#btn_remove"))

            screen.action_delete_current()
            await pilot.pause()
            assert editor.display is False
            assert screen.query_one("#empty_entities").display is True
            assert screen.query_one("#btn_preview", Button).disabled is True

            await pilot.click("#btn_add_entity")
            await pilot.pause()
            assert editor.display is True
            assert screen.query_one("#ent_type", Select).value == EntityType.PROTEIN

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
            screen.action_delete_current()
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

            # Reverse complement appends a new DNA entity instead of rewriting this one.
            reverse_button = screen.query_one("#btn_reverse_complement")
            assert await pilot.click(reverse_button)
            await pilot.pause()
            assert len(app.job.entities) == 3
            assert app.job.entities[2].sequence == "CGTT"
            assert screen.query_one("#ent_sequence", TextArea).text == "CGTT"

            assert await pilot.click("#btn_more")
            await pilot.pause()
            mod_button = screen.query_one("#btn_modifications")
            assert await pilot.click(mod_button)
            await pilot.pause()
            editor = app.screen
            await pilot.click("#residue-1")
            await pilot.pause()
            assert "1 C" in str(editor.query_one("#na_mod_target").render())
            choice = editor.query_one("#na_mod_choice", Select)
            assert choice.disabled is False
            choice.value = "5CM"
            await pilot.pause()
            assert len(editor.modifications) == 1
            await pilot.click("#save_mods")
            await pilot.pause()

            screen._selected = 1
            screen._load_editor(1)
            await pilot.pause()
            assert await pilot.click("#btn_more")
            await pilot.pause()
            assert screen.query_one("#btn_modifications").display
            assert not screen.query_one("#btn_reverse_complement").display
            mod_button = screen.query_one("#btn_modifications")
            assert await pilot.click(mod_button)
            await pilot.pause()
            editor = app.screen
            await pilot.click("#residue-2")
            await pilot.pause()
            choice = editor.query_one("#na_mod_choice", Select)
            assert choice.disabled is False
            choice.value = "2MG"
            await pilot.pause()
            await pilot.click("#save_mods")
            await pilot.pause()

            data = build_af3_dict(app.job)["sequences"]
            assert data[0]["dna"]["sequence"] == "AACG"
            assert "modifications" not in data[0]["dna"]
            assert data[1]["rna"]["modifications"] == [
                {"modificationType": "2MG", "basePosition": 2}
            ]
            assert data[2]["dna"]["sequence"] == "CGTT"
            assert data[2]["dna"]["modifications"] == [
                {"modificationType": "5CM", "basePosition": 1}
            ]

    asyncio.run(scenario())


def test_custom_msa_editor_is_entity_scoped_and_advanced_has_no_msa(tmp_path):
    unpaired_path = tmp_path / "unpaired.a3m"
    unpaired_path.write_text(">query\nACDE\n", encoding="utf-8")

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
            radio = msa.query_one("#msa_mode", RadioSet)
            assert radio.pressed_index == 0
            assert msa.query_one("#save_msa", Button).disabled is False
            assert msa.query_one("#msa_uploads").display is False
            assert not list(msa.query("#msa_btn_paired"))
            assert not list(msa.query("#msa_btn_unpaired"))

            await pilot.click("#msa_upload")
            await pilot.pause()
            assert msa.query_one("#msa_uploads").display is True
            assert msa.query_one("#msa_paired_path", Input).display is True
            assert msa.query_one("#msa_unpaired_path", Input).display is True
            assert msa.query_one("#save_msa", Button).disabled is True
            msa.query_one("#msa_unpaired_path", Input).value = str(unpaired_path)
            await pilot.pause()
            assert msa.query_one("#save_msa", Button).disabled is False
            await pilot.click("#save_msa")
            await pilot.pause()
            assert len(app.job.entities) == 1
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
        app.job.entities = [EntitySpec(entity_type=EntityType.PROTEIN, sequence="MSSE")]
        async with app.run_test(size=(120, 40)) as pilot:
            composer = app.screen
            composer._selected = 0
            composer._load_editor(0)
            await pilot.click("#btn_more")
            await pilot.click("#btn_ptms")
            await pilot.pause()
            editor = app.screen
            assert editor.query_one("#residue-1", Button).disabled is True
            assert editor.query_one("#residue-2", Button).disabled is False
            await pilot.click("#residue-2")
            await pilot.pause()
            choice = editor.query_one("#ptm_choice", Select)
            assert choice.disabled is False
            choice.value = "SEP"
            await pilot.pause()

            # Glycan chains require picking a root sugar.
            await pilot.click("#residue-3")
            await pilot.pause()
            choice = editor.query_one("#ptm_choice", Select)
            choice.value = "GLYCAN"
            await pilot.pause()
            assert editor.query_one("#ptm_glycan_row").display is True
            editor.query_one("#ptm_glycan_root", Select).value = "NAG"
            await pilot.pause()
            assert len(editor.modifications) == 2

            await pilot.click("#save_mods")
            await pilot.pause()
            assert composer._commit_selected_editor()
            protein = build_af3_dict(app.job)["sequences"][0]["protein"]
            assert protein["modifications"] == [
                {"ptmType": "SEP", "ptmPosition": 2},
                {"ptmType": "NAG", "ptmPosition": 3},
            ]

    asyncio.run(scenario())


def test_template_editor_loads_server_mapping_json(tmp_path):
    template_path = tmp_path / "template.cif"
    template_path.write_text("data_template\n", encoding="utf-8")
    mapping_path = tmp_path / "query_to_hit.json"
    mapping_path.write_text(
        json.dumps([
            {
                "name": template_path.name,
                "queryIndices": [0, 2],
                "templateIndices": [3, 5],
            }
        ]),
        encoding="utf-8",
    )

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
            await pilot.click("#tpl_upload")
            await pilot.pause()
            editor.query_one("#template_mapping_path", Input).value = str(mapping_path)
            load_button = editor.query_one("#load_template_mapping", Button)
            editor.query_one("#dialog").scroll_to_widget(
                load_button, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            await pilot.click(load_button)
            await pilot.pause()
            assert len(editor.templates) == 1
            template = editor.templates[0]
            assert template.mmcif_path == str(template_path.resolve())
            assert template.query_indices == [0, 2]
            assert template.template_indices == [3, 5]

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
            radios = editor.query_one("#tpl_mode", RadioSet)
            assert radios.pressed_index == 1
            assert editor.query_one("#template_upload_panel").display is False
            assert editor.query_one("#template_date_row").display is False
            await pilot.click("#tpl_date")
            await pilot.pause()
            assert editor.query_one("#template_date_row").display is True
            await pilot.click("#tpl_upload")
            await pilot.pause()
            assert editor.query_one("#template_upload_panel").display is True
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
            screen.query_one("#ent_sequence", TextArea).text = "ACDE"
            await pilot.pause()
            assert screen.query_one("#btn_preview", Button).disabled is False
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
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE" * 9),
            EntitySpec(entity_type=EntityType.LIGAND, ccd_code="ATP", copies=3),
        ]
        async with app.run_test(size=(100, 30)) as pilot:
            app.push_screen(PreviewScreen(app.job))
            await pilot.pause()
            screen = app.screen

            name = screen.query_one("#job_name", Input).value
            assert re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{2}:\d{2}", name)
            assert app.job.name == name
            assert screen.query_one("#name_hint").display is True

            seed_input = screen.query_one("#model_seed", Input)
            assert seed_input.value == ""
            assert seed_input.placeholder == "Auto"
            assert seed_input.disabled is True
            assert screen.query_one("#seed_auto", Switch).value is True
            assert app.job.model_seeds == []

            table = screen.query_one("#summary_table", DataTable)
            assert table.row_count == 2
            rows = screen._summary_rows()
            assert rows[0][0] == "Protein"
            assert rows[0][1] == "1"
            assert rows[0][2] == "ACDE" * 9
            assert rows[1][0] == "Ligand"
            assert rows[1][1] == "3"
            assert rows[1][2] == "ATP – Adenosine triphosphate"

            quota = str(screen.query_one("#quota", Static).render())
            assert quota == "Remaining jobs: Unlimited"

            for widget_id in ("#json_preview", "#script_preview"):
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
            for button_id in ("#btn_back", "#btn_submit"):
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
            await asyncio.wait_for(app.workers.wait_for_complete(), timeout=5)
            await pilot.pause()
            refreshed = history.store.read_meta(job_dir)
            assert refreshed["status"] == "failed"
            assert refreshed["donau_state"] == "FAILED"

            history.query_one("#history_status", Select).value = "failed"
            await pilot.pause()
            assert len(history._metas) == 1
            assert history._metas[0]["job_id"] == job_dir.name

    asyncio.run(scenario())


def test_history_filters_hide_examples_and_show_saved_drafts(tmp_path, monkeypatch):
    draft = JobStore(root=tmp_path).save_draft(JobSpec(name="draft"))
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
            assert history._metas == []

            status.value = "all"
            await pilot.pause()
            await pilot.click("#btn_status_filters")
            await pilot.pause()
            app.screen.query_one("#history_filter_choices").select("saved_draft")
            await pilot.click("#btn_apply_history_filter")
            await pilot.pause()
            assert app.screen is history
            assert len(history._metas) == 1
            assert history._metas[0]["job_id"] == draft.name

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
            info_table = history._information_table(
                {**failed_meta, "spec": failed_job.model_dump(mode="json")}
            )
            assert str(info_table.title) == "Information"
            assert [str(column.header) for column in info_table.columns] == [
                "Type", "Copies", "Sequence"
            ]
            from rich.console import Console

            console = Console(width=120, record=True)
            console.print(info_table)
            info_text = console.export_text()
            assert "Protein" in info_text
            assert "ACDE" in info_text
            detail = str(history.query_one("#detail", Static).render())
            assert "line 2" in detail
            assert "line 11" in detail
            assert "line 0" in detail
            failed_result = history.query_one("#result", Static)
            assert failed_result.has_class("failed")
            failed_text = str(failed_result.render())
            assert "JOB FAILED" in failed_text

            history._render_detail(store.read_meta(completed_dir))
            result = history.query_one("#result", Static)
            assert result.has_class("success")
            completed_text = str(result.render())
            assert "JOB SUCCEEDED" in completed_text
            assert "/data/af3/completed-job/output" in completed_text
            assert "00:01:15" in completed_text

            # Inline rename/delete inputs are gone; the row actions and the
            # detail panel's Refresh button replace them.
            for missing in ("#rename_name", "#delete_confirm"):
                assert not list(history.query(missing))
            assert str(history.query_one("#btn_rename", Button).label) == "Rename"
            refresh_button = history.query_one("#btn_detail_refresh", Button)
            assert str(refresh_button.label) == "Refresh"

    asyncio.run(scenario())


def test_history_result_panel_matches_job_status(tmp_path, monkeypatch):
    store = JobStore(root=tmp_path)
    draft_job = JobSpec(
        name="draft-job",
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
    )
    draft_dir = store.save_draft(draft_job)
    running_job = JobSpec(
        name="running-job",
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
    )
    running_dir = store.save_draft(running_job)
    store.update_status(running_dir, "in_progress", dsub_job_id="777")
    monkeypatch.setattr(
        "af3_tui.screens.history.JobStore", lambda: JobStore(root=tmp_path)
    )
    monkeypatch.setattr(HistoryScreen, "_sync_donau_statuses", lambda self: None)

    async def scenario():
        app = Af3TuiApp()
        async with app.run_test() as pilot:
            history = HistoryScreen(app.job)
            app.push_screen(history)
            await pilot.pause()

            result = history.query_one("#result", Static)
            assert "Select a job to see results." in str(result.render())

            history._render_detail(store.read_meta(draft_dir))
            assert not result.has_class("success", "failed", "running")
            assert "SAVED DRAFT" in str(result.render())
            assert "not been submitted" in str(result.render())

            history._render_detail(store.read_meta(running_dir))
            assert result.has_class("running")
            assert "JOB RUNNING" in str(result.render())
            assert "IN_PROGRESS" in str(result.render())
            assert not result.has_class("success", "failed")

            history._clear_selection("Select a job")
            assert "Select a job" in str(history.query_one("#detail", Static).render())
            assert "Select a job to see results." in str(result.render())
            assert history.query_one("#btn_detail_refresh", Button).disabled is True

    asyncio.run(scenario())


def test_history_clone_returns_to_compose_for_draft_and_completed(tmp_path, monkeypatch):
    monkeypatch.setattr(HistoryScreen, "_sync_donau_statuses", lambda self: None)
    store = JobStore(root=tmp_path)
    specs = {}
    dirs = {}
    for status in ("saved_draft", "completed"):
        spec = JobSpec(
            name=f"{status}-origin",
            entities=[
                EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE"),
                EntitySpec(
                    entity_type=EntityType.LIGAND, ccd_code="ATP", copies=2
                ),
            ],
            model_seeds=[5],
        )
        job_dir = store.save_draft(spec)
        if status == "completed":
            store.update_status(
                job_dir,
                "completed",
                dsub_job_id="42",
                extra={"paths": {"output": "/data/af3/cloned/output"}},
            )
        specs[status] = spec
        dirs[status] = job_dir

    def assert_compose_reflects_clone(compose):
        items = [
            str(item.query_one(Label).render())
            for item in compose.query_one("#entity_list", ListView).children
        ]
        assert len(items) == 2
        assert "protein:ACDE (4aa) x1" in items[0]
        assert "ligand:ATP x2" in items[1]
        assert compose.query_one("#ent_sequence", TextArea).text == "ACDE"
        assert compose.query_one("#ent_copies", Input).value == "1"
        assert compose.job.total_tokens() == 6
        assert compose.query_one("#empty_entities", Static).display is False
        sequence_error = compose.query_one("#sequence_error", Label)
        assert str(sequence_error.render()) == ""
        assert sequence_error.display is False

    async def scenario():
        app = Af3TuiApp()
        app.job.jobs_root = str(tmp_path)
        app.job.entities = []
        async with app.run_test(size=(120, 40)) as pilot:
            # Draft path: History opened from Compose.
            history = HistoryScreen(app.job)
            app.push_screen(history)
            await pilot.pause()
            index = next(
                i
                for i, meta in enumerate(history._metas)
                if meta.get("job_id") == dirs["saved_draft"].name
            )
            history.query_one("#job_list").index = index
            await pilot.pause()
            await pilot.click("#btn_clone")
            await pilot.pause()
            assert isinstance(app.screen, ComposeScreen)
            assert app.job.name == "saved_draft-origin"
            assert [entity.sequence for entity in app.job.entities] == ["ACDE", ""]
            assert app.job.entities[1].ccd_code == "ATP"
            assert app.job.entities[1].copies == 2
            assert app.job.model_seeds == [5]
            compose = app.screen
            assert_compose_reflects_clone(compose)

            # Completed path: History opened from Preview (regression: must still
            # land back on Compose instead of staying on Preview).
            app.job.entities = []
            app.push_screen(PreviewScreen(app.job))
            await pilot.pause()
            history = HistoryScreen(app.job)
            app.push_screen(history)
            await pilot.pause()
            index = next(
                i
                for i, meta in enumerate(history._metas)
                if meta.get("job_id") == dirs["completed"].name
            )
            history.query_one("#job_list").index = index
            await pilot.pause()
            await pilot.click("#btn_clone")
            await pilot.pause()
            assert isinstance(app.screen, ComposeScreen)
            assert app.job.name == "completed-origin"
            assert [entity.sequence for entity in app.job.entities] == ["ACDE", ""]
            assert app.job.entities[1].ccd_code == "ATP"
            assert app.job.model_seeds == [5]
            assert_compose_reflects_clone(app.screen)

    asyncio.run(scenario())


def test_history_delete_requires_confirmation_and_removes_job(tmp_path, monkeypatch):
    monkeypatch.setattr(HistoryScreen, "_sync_donau_statuses", lambda self: None)
    store = JobStore(root=tmp_path)
    job = JobSpec(
        name="delete-me",
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
    )
    job_dir = store.save_draft(job)

    async def scenario():
        app = Af3TuiApp()
        app.job.jobs_root = str(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            history = HistoryScreen(app.job)
            app.push_screen(history)
            await pilot.pause()
            index = next(
                i
                for i, meta in enumerate(history._metas)
                if meta.get("job_id") == job_dir.name
            )
            job_list = history.query_one("#job_list", ListView)
            job_list.index = None
            await pilot.pause()
            job_list.index = index
            await pilot.pause()
            delete_button = history.query_one("#btn_delete", Button)
            assert str(delete_button.label) == "Delete"

            assert await pilot.click("#btn_delete")
            await pilot.pause()
            dialog = app.screen
            assert isinstance(dialog, DeleteJobConfirmScreen)
            message = str(
                dialog.query_one("#delete_job_confirm_message", Label).render()
            )
            assert "delete-me" in message
            assert job_dir.exists()

            assert await pilot.click("#btn_delete_job_cancel")
            await pilot.pause()
            assert job_dir.exists()

            assert await pilot.click("#btn_delete")
            await pilot.pause()
            assert await pilot.click("#btn_delete_job_confirm")
            await pilot.pause()
            assert not job_dir.exists()
            assert all(meta.get("job_id") != job_dir.name for meta in history._metas)

    asyncio.run(scenario())


def test_history_detail_refresh_shows_feedback_and_updates_status(tmp_path, monkeypatch):
    store = JobStore(root=tmp_path)
    job = JobSpec(
        name="running-job",
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
    )
    job_dir = store.save_draft(job)
    store.update_status(job_dir, "in_progress", dsub_job_id="777")
    release = threading.Event()
    calls = []

    def fake_query(self, job_id):
        calls.append(job_id)
        release.wait(timeout=5)
        return {
            "state": "DONE",
            "start_time": "t0",
            "end_time": "t1",
            "wallclock_duration": 60,
        }

    monkeypatch.setattr(
        "af3_tui.screens.history.DsubSubmitter.query_job_info", fake_query
    )
    monkeypatch.setattr(
        "af3_tui.screens.history.JobStore", lambda: JobStore(root=tmp_path)
    )
    monkeypatch.setattr(HistoryScreen, "_sync_donau_statuses", lambda self: None)

    async def scenario():
        app = Af3TuiApp()
        async with app.run_test(size=(100, 32)) as pilot:
            history = HistoryScreen(app.job)
            app.push_screen(history)
            await pilot.pause()
            index = next(
                i
                for i, meta in enumerate(history._metas)
                if meta.get("job_id") == job_dir.name
            )
            job_list = history.query_one("#job_list", ListView)
            job_list.index = None
            await pilot.pause()
            job_list.index = index
            await pilot.pause()
            assert history._selected_id == job_dir.name
            button = history.query_one("#btn_detail_refresh", Button)
            assert await pilot.click("#btn_detail_refresh")
            for _ in range(100):
                await pilot.pause(0.05)
                if calls:
                    break
            assert calls == ["777"]
            assert str(button.label) == "Refreshing…"
            assert button.disabled is True
            assert "Refreshing" in str(history.query_one("#result", Static).render())

            release.set()
            for _ in range(60):
                await pilot.pause(0.05)
                if str(button.label) == "Refresh":
                    break
            assert str(button.label) == "Refresh"
            assert button.disabled is False
            assert store.read_meta(job_dir)["status"] == "completed"
            result = history.query_one("#result", Static)
            assert result.has_class("success")
            assert "JOB SUCCEEDED" in str(result.render())

    asyncio.run(scenario())


def test_all_buttons_use_default_variant(tmp_path, monkeypatch):
    monkeypatch.setattr(HistoryScreen, "_sync_donau_statuses", lambda self: None)

    async def scenario():
        app = Af3TuiApp()
        app.job.jobs_root = str(tmp_path)
        app.job.entities = [
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="MSSE")
        ]

        def assert_default(where):
            for button in app.screen.query(Button):
                assert button.variant == "default", (
                    where,
                    str(button.label),
                    button.variant,
                )

        async with app.run_test(size=(120, 40)) as pilot:
            assert_default("compose")
            app.push_screen(AdvancedScreen(app.job))
            await pilot.pause()
            assert_default("advanced")
            app.pop_screen()
            await pilot.pause()
            app.push_screen(PreviewScreen(app.job))
            await pilot.pause()
            assert_default("preview")
            app.pop_screen()
            await pilot.pause()
            app.push_screen(HistoryScreen(app.job))
            await pilot.pause()
            assert_default("history")
            app.pop_screen()
            await pilot.pause()
            app.push_screen(PtmEditorScreen(app.job.entities[0]))
            await pilot.pause()
            assert_default("ptm-dialog")
            app.pop_screen()
            await pilot.pause()
            app.push_screen(
                NucleicAcidModificationEditorScreen(
                    EntitySpec(entity_type=EntityType.DNA, sequence="ACGT")
                )
            )
            await pilot.pause()
            assert_default("dna-modification-dialog")
            app.pop_screen()
            await pilot.pause()
            app.push_screen(BulkSubmitConfirmScreen(3))
            await pilot.pause()
            assert_default("bulk-confirm-dialog")
            app.pop_screen()
            await pilot.pause()
            app.push_screen(DeleteJobConfirmScreen("job"))
            await pilot.pause()
            assert_default("delete-confirm-dialog")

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
            app.screen.query_one("#seed_auto", Switch).value = False
            await pilot.pause()
            app.screen.query_one("#model_seed", Input).value = "17"
            app.screen._do_submit(dry_run=False)
            await pilot.pause()
            assert isinstance(app.screen, HistoryScreen)
            assert submitted_settings == [("Submitted_job", [17])]

    asyncio.run(scenario())


def test_sequence_placeholder_matches_server_per_entity_type():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test(size=(120, 40)) as pilot:
            screen = app.screen
            text_area = screen.query_one("#ent_sequence", TextArea)
            assert text_area.placeholder == "Input"

            screen.query_one("#ent_type", Select).value = EntityType.DNA
            await pilot.pause()
            assert text_area.display is True
            assert text_area.placeholder == "5'--3' single strand"

            screen.query_one("#ent_type", Select).value = EntityType.RNA
            await pilot.pause()
            assert text_area.placeholder == "5'--3' single strand"

            screen.query_one("#ent_type", Select).value = EntityType.LIGAND
            await pilot.pause()
            assert text_area.display is False
            assert screen.query_one("#ent_ccd", Select).display is True

            screen.query_one("#ent_type", Select).value = EntityType.ION
            await pilot.pause()
            assert screen.query_one("#ent_ion", Select).display is True

            screen.query_one("#ent_type", Select).value = EntityType.CCD_CODE
            await pilot.pause()
            assert screen.query_one("#ent_ccd_code", Input).display is True
            ccd_version = str(screen.query_one("#ccd_version", Label).render())
            assert ccd_version.startswith("CCD version: ")

    asyncio.run(scenario())


def test_preview_summary_formats_nucleic_nucleotides_ions_and_ccd():
    async def scenario():
        app = Af3TuiApp()
        app.job.entities = [
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE"),
            EntitySpec(entity_type=EntityType.DNA, sequence="ACGT"),
            EntitySpec(entity_type=EntityType.RNA, sequence="ACGU"),
            EntitySpec(entity_type=EntityType.LIGAND, ccd_code="ATP"),
            EntitySpec(entity_type=EntityType.ION, ccd_code="MG"),
            EntitySpec(entity_type=EntityType.CCD_CODE, ccd_code="SAH"),
        ]
        async with app.run_test(size=(120, 40)) as pilot:
            preview = PreviewScreen(app.job)
            app.push_screen(preview)
            await pilot.pause()
            rows = preview._summary_rows()
            assert rows[0] == ("Protein", "1", "ACDE")
            assert rows[1] == ("DNA", "1", "5'-ACGT-3'")
            assert rows[2] == ("RNA", "1", "5'-ACGU-3'")
            assert rows[3] == ("Ligand", "1", "ATP – Adenosine triphosphate")
            assert rows[4] == ("Ion", "1", "Mg²⁺")
            assert rows[5][0] == "CCD Code"
            assert rows[5][2].startswith("SAH")

    asyncio.run(scenario())


def test_export_archive_matches_server_file_layout(tmp_path):
    job_dir = tmp_path / "history-job"
    job_dir.mkdir()
    output_dir = job_dir / "output" / "run"
    output_dir.mkdir(parents=True)
    spec = JobSpec(
        name="archive job",
        model_seeds=[22],
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
    )
    for sample in range(5):
        sample_dir = output_dir / f"seed-22_sample-{sample}"
        sample_dir.mkdir()
        (sample_dir / "model.cif").write_text(
            f"sample {sample}\n", encoding="utf-8"
        )
        (sample_dir / "summary_confidences.json").write_text(
            "{}\n", encoding="utf-8"
        )
        (sample_dir / "confidences.json").write_text(
            "{}\n", encoding="utf-8"
        )
    (output_dir / "ranking_scores.csv").write_text(
        "seed,sample,ranking_score\n"
        + "".join(f"tensor(22),{sample},{sample}\n" for sample in range(5)),
        encoding="utf-8",
    )
    (output_dir / "run_data.json").write_text(
        json.dumps(
            {
                "sequences": [
                    {
                        "protein": {
                            "id": "A",
                            "sequence": "ACDE",
                            "unpairedMsa": ">A\nACDE\n",
                            "templates": [
                                {
                                    "mmcif": "data_template\n",
                                    "queryIndices": [0],
                                    "templateIndices": [1],
                                }
                            ],
                        }
                    }
                ]
            }
        ),
        encoding="utf-8",
    )
    (output_dir / "TERMS_OF_USE.md").write_text(
        "Terms\n", encoding="utf-8"
    )
    meta = {
        "name": spec.name,
        "paths": {"output": str(job_dir / "output")},
        "spec": spec.model_dump(mode="json"),
    }

    archive_path = export_server_archive(job_dir, meta)

    import zipfile

    with zipfile.ZipFile(archive_path) as archive:
        names = archive.namelist()
        assert f"fold_archive_job_model_0.cif" in names
        assert f"fold_archive_job_model_4.cif" in names
        assert f"fold_archive_job_summary_confidences_0.json" in names
        assert f"fold_archive_job_full_data_0.json" in names
        assert f"fold_archive_job_job_request.json" in names
        assert "terms_of_use.md" in names
        assert "fold_archive_job_unpaired_msa_chains_A.a3m" in names
        assert "templates/fold_archive_job_template_hit_1_chains_A.cif" in names
        mapping_name = "templates/fold_archive_job_template_hits_chains_A_query_to_hit.json"
        assert mapping_name in names
        mapping = json.loads(archive.read(mapping_name))
        assert mapping[0]["queryIndices"] == [0]
        assert archive.read("fold_archive_job_model_0.cif") == b"sample 4\n"
        request = json.loads(archive.read("fold_archive_job_job_request.json"))
        assert request["dialect"] == "alphafoldserver"
        assert request["modelSeeds"] == ["22"]
        assert request["sequences"][0]["proteinChain"]["sequence"] == "ACDE"


def test_history_row_actions_match_server_menu(tmp_path, monkeypatch):
    monkeypatch.setattr(HistoryScreen, "_sync_donau_statuses", lambda self: None)
    store = JobStore(root=tmp_path)
    job = JobSpec(
        name="row-actions",
        entities=[EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE")],
    )
    job_dir = store.save_draft(job)

    async def scenario():
        app = Af3TuiApp()
        app.job.jobs_root = str(tmp_path)
        async with app.run_test(size=(120, 40)) as pilot:
            history = HistoryScreen(app.job)
            app.push_screen(history)
            await pilot.pause()
            labels = [
                str(history.query_one(button_id, Button).label)
                for button_id in (
                    "#btn_delete",
                    "#btn_export",
                    "#btn_clone",
                    "#btn_rename",
                    "#btn_back",
                )
            ]
            assert labels == [
                "Delete",
                "Export",
                "Clone and reuse",
                "Rename",
                "Back",
            ]

            index = next(
                i
                for i, meta in enumerate(history._metas)
                if meta.get("job_id") == job_dir.name
            )
            history.query_one("#job_list", ListView).index = index
            await pilot.pause()

            history._export()
            await pilot.pause()

            history._rename()
            await pilot.pause()
            assert isinstance(app.screen, RenameJobScreen)
            app.screen.query_one("#rename_job_input", Input).value = "renamed-job"
            await pilot.click("#btn_rename_job_confirm")
            await pilot.pause()
            assert store.read_meta(job_dir)["name"] == "renamed-job"

    asyncio.run(scenario())


def test_more_menu_options_follow_sequence_validity():
    async def scenario():
        app = Af3TuiApp()
        async with app.run_test(size=(120, 40)) as pilot:
            screen = app.screen
            await pilot.click("#btn_add_entity")
            await pilot.pause()
            more = screen.query_one("#btn_more", Button)
            screen.query_one("#main").scroll_to_widget(
                more, center=True, animate=False, immediate=True
            )
            await pilot.pause()
            assert await pilot.click(more)
            await pilot.pause()
            protein_options = ("#btn_ptms", "#btn_custom_msa", "#btn_template_settings")
            assert all(
                screen.query_one(button_id, Button).disabled
                for button_id in protein_options
            )
            assert screen.query_one("#btn_delete", Button).disabled is False

            screen.query_one("#ent_sequence", TextArea).text = "ACDE1"
            await pilot.pause()
            assert all(
                screen.query_one(button_id, Button).disabled
                for button_id in protein_options
            )

            screen.query_one("#ent_sequence", TextArea).text = "ACDE"
            await pilot.pause()
            assert all(
                not screen.query_one(button_id, Button).disabled
                for button_id in protein_options
            )

            screen.query_one("#ent_sequence", TextArea).text = "ACGT"
            screen.query_one("#ent_type", Select).value = EntityType.DNA
            await pilot.pause()
            assert all(
                not screen.query_one(button_id, Button).display
                for button_id in protein_options
            )
            modifications = screen.query_one("#btn_modifications", Button)
            assert modifications.display is True
            assert modifications.disabled is False
            assert screen.query_one("#btn_reverse_complement", Button).display is True
            assert screen.query_one("#btn_delete", Button).disabled is False

    asyncio.run(scenario())


def test_compose_more_menu_is_anchored_and_each_option_opens():
    async def scenario():
        app = Af3TuiApp()
        app.job.entities = [
            EntitySpec(entity_type=EntityType.PROTEIN, sequence="ACDE"),
            EntitySpec(entity_type=EntityType.DNA, sequence="AAGC"),
        ]
        async with app.run_test(size=(120, 60)) as pilot:
            screen = app.screen
            screen._adding_new_entity = False
            screen._selected = 0
            screen._refresh_list()
            screen._load_editor(0)
            await pilot.pause()

            async def open_menu():
                assert await pilot.click("#btn_more")
                await pilot.pause()
                menu = screen.query_one("#more_menu")
                assert menu.display is True
                return menu

            menu = await open_menu()
            more = screen.query_one("#btn_more", Button)
            assert menu.region.right <= screen.size.width
            assert menu.region.x <= more.region.x <= menu.region.right
            assert menu.region.y == more.region.bottom
            assert menu.region.bottom <= app.screen.size.height
            for option in ("#btn_ptms", "#btn_custom_msa", "#btn_template_settings"):
                assert screen.query_one(option, Button).display is True
            assert screen.query_one("#btn_modifications", Button).display is False

            assert await pilot.click("#btn_ptms")
            await pilot.pause()
            assert isinstance(app.screen, PtmEditorScreen)
            app.pop_screen()
            await pilot.pause()

            await open_menu()
            assert await pilot.click("#btn_custom_msa")
            await pilot.pause()
            assert isinstance(app.screen, CustomMsaEditorScreen)
            app.pop_screen()
            await pilot.pause()

            await open_menu()
            assert await pilot.click("#btn_template_settings")
            await pilot.pause()
            assert isinstance(app.screen, TemplateSettingsScreen)
            app.pop_screen()
            await pilot.pause()

            screen._selected = 1
            screen._load_editor(1)
            await pilot.pause()
            await open_menu()
            assert screen.query_one("#btn_modifications", Button).display is True
            assert await pilot.click("#btn_modifications")
            await pilot.pause()
            assert isinstance(app.screen, NucleicAcidModificationEditorScreen)
            app.pop_screen()
            await pilot.pause()

            await open_menu()
            assert await pilot.click("#btn_reverse_complement")
            await pilot.pause()
            assert len(app.job.entities) == 3
            assert app.job.entities[-1].sequence == "GCTT"

            await open_menu()
            assert await pilot.click("#btn_delete")
            await pilot.pause()
            assert len(app.job.entities) == 2

    asyncio.run(scenario())
