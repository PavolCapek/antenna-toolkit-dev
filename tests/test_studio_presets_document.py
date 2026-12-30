from __future__ import annotations

import pytest
from PySide6.QtWidgets import QComboBox

from studio_dirty_state_base import *
from studio_desk import DeskPage


pytestmark = [pytest.mark.qt_slow, pytest.mark.gui_workflow]


class StudioPresetsDocumentTests(StudioDirtyStateBase):
    def _select_preset(self, name, values):
        self.window.global_presets[name] = values
        self.window.preset_store.save_preset(name, values)
        self.window.refresh_preset_list(select_name=name)

    def test_opening_presets_follows_project_and_protects_other_drafts(self) -> None:
        self.assign_preset("Assigned", smooth2=5)
        self.window.save_project_changes()
        self._select_preset("Other", {"smooth2": 1})
        self.window.desk_nav.button(DeskPage.PRESETS).click()
        self.assertEqual(self.window.current_preset_name(), "Assigned")
        self.assertEqual(self.window.preset_editor.plot_smooth.value(), 5)

        self._select_preset("Other", {"smooth2": 1})
        self.window.preset_editor.plot_smooth.setValue(3)
        self.window._show_document_tab()
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel) as prompt:
            self.window.desk_nav.button(DeskPage.PRESETS).click()
        prompt.assert_called_once()
        self.assertEqual(self.window.current_preset_name(), "Other")
        self.assertEqual(self.window.preset_editor.plot_smooth.value(), 3)
        self.assertIn("Assigned", self.window.preset_state_label.text())
        self.assertEqual(self.window.current_preset_settings().smooth2, 5)

    def test_project_change_on_presets_page_selects_assigned_preset(self) -> None:
        self.assign_preset("First", smooth2=5)
        self.window.save_project_changes()
        self._select_preset("Second", {"smooth2": 1})
        self.window.desk_nav.button(DeskPage.PRESETS).click()
        self.window.project_store.save_project(ProjectRecord(name="Other", slug="other", active_preset="Second"))
        self.window.refresh_project_list(select_slug="other")
        self.assertEqual(self.window.current_preset_name(), "Second")
        self.assertEqual(self.window.preset_editor.plot_smooth.value(), 1)

    def test_saving_linked_preset_changes_effective_settings_without_resaving_project(self) -> None:
        self.assign_preset("Shared", smooth=9, pdf_metadata_author="Shared author")
        self.window.adf_model.setText("Project model")
        self.window.save_project_changes()
        project_file = self.project.project_file(self.window.project_store.root)
        saved_project = project_file.read_bytes()
        before = self.window._current_stage_snapshot("beam")

        editor = self.window.preset_editor
        editor.beam_smooth.setValue(14)
        editor.cartesian_figure_width.setValue(10.5)
        editor.polar_azimuth_line1.set_color("#101010")
        editor.polar_azimuth_line1.set_style("dashed")
        editor.pdf_metadata_author.setText("Updated author")
        self.assertEqual(self.window.current_preset_settings().smooth, 9)
        self.assertEqual(self.window.selected_pdf_metadata_author(), "Shared author")
        self.window.preset_save_button.click()

        self.assertEqual(project_file.read_bytes(), saved_project)
        self.assertFalse(self.window.has_unsaved_project_changes())
        settings = self.window.current_preset_settings()
        self.assertEqual(settings.smooth, 14)
        self.assertEqual(settings.cartesian_figure_width, 10.5)
        self.assertEqual(settings.polar_azimuth_line_1_color, "#101010")
        self.assertEqual(settings.polar_azimuth_line_1_style, "dashed")
        self.assertEqual(settings.pdf_metadata_author, "Updated author")
        self.assertEqual(settings.adf_model, "Project model")
        self.assertNotEqual(self.window._current_stage_snapshot("beam"), before)
        self.assertEqual(self.window.project_store.load_project(self.project.slug).settings, {"adf_model": "Project model"})
        self.assertNotIn("adf_model", self.window.preset_store.load_presets()["Shared"])

        self.window.refresh_project_list(select_slug=self.project.slug)
        self.assertEqual(self.window.current_preset_settings().smooth, 14)

    def test_project_has_only_project_fields(self) -> None:
        document = self.window.desk_pages.widget(DeskPage.PROJECT_DOCUMENT)
        self.assertTrue(document.isAncestorOf(self.window.adf_model))
        self.assertFalse(document.findChildren(QComboBox))
        editor = self.window.preset_editor
        pdf_settings = next(editor.widget(i) for i in range(editor.count()) if editor.tabText(i) == "PDF settings")
        self.assertTrue(pdf_settings.isAncestorOf(editor.pdf_metadata_author))
        self.assertGreaterEqual(editor.datasheet_template_combo.findData("Datasheet - RFE.pdf"), 0)

    def test_compliance_values_round_trip_and_update_the_pipeline(self) -> None:
        self.assign_preset("Compliance Preset")
        before = self.window._current_stage_snapshot("compliance")
        editor = self.window.preset_editor
        editor.compliance_fmin.setValue(4.9)
        editor.compliance_fmax.setValue(6.1)
        editor.compliance_omit_angle_range.setText("178-180")
        editor.compliance_sector_width.setValue(90.0)
        editor.compliance_sector_center.setValue(5.5)
        self.assertEqual(self.window._current_stage_snapshot("compliance"), before)
        self.window.preset_save_button.click()

        loaded = self.window.preset_store.load_presets()["Compliance Preset"]
        expected = {
            "compliance_fmin": 4.9, "compliance_fmax": 6.1, "compliance_omit_angle_range": "178-180",
            "compliance_sector_width": 90.0, "compliance_sector_center": 5.5,
        }
        self.assertEqual({key: loaded[key] for key in expected}, expected)
        self.assertNotEqual(self.window._current_stage_snapshot("compliance"), before)

    def test_missing_datasheet_template_is_reported_from_linked_preset(self) -> None:
        self.assign_preset("Missing template", datasheet_template="Missing Style.pdf")
        self.assertIn("Missing Style.pdf", " ".join(self.window._run_preflight_messages(["datasheet"])))

    def test_missing_preset_blocks_generation_until_reassigned(self) -> None:
        self.window._assign_project_preset("Missing preset")
        self.assertEqual(self.window._run_preflight_issues(["beam"])[0].code, "missing_preset")
        self.assertFalse(self.window.project_run_beam_action.isEnabled())
        self.window._assign_project_preset("")
        self.assertNotIn("missing_preset", {issue.code for issue in self.window._run_preflight_issues(["beam"])})

    def test_preset_preview_cancel_and_link_preserve_project_inputs(self) -> None:
        original_preset = {"smooth": 11, "adf_model": "Shared model", "plot_line_1": "#123456"}
        self._select_preset("Preset A", original_preset)
        self.window.adf_model.setText("Project model")
        self.window.preset_editor.beam_smooth.setValue(20)
        self.window._add_ffs_files([{"path": "Input data/sample.ffs", "enabled": True, "port_label": "H"}])
        self.window._set_touchstone("Input data/sample.s1p")
        self.window._set_technical_data("Input data/technical.xlsx")
        self.window._set_radiation_frequency_selection([5.8])
        before = self.window.current_project().to_dict()

        with mock.patch.object(self.window, "_preview_preset_changes", return_value=False) as preview:
            self.window.preset_apply_button.click()
        self.assertIn("Beam smoothing: 5 -> 11", preview.call_args.args[2])
        self.assertEqual(self.window.current_project().to_dict(), before)

        with mock.patch.object(self.window, "_preview_preset_changes", return_value=True):
            self.window.preset_apply_button.click()
        settings = self.window.current_preset_settings()
        self.assertEqual(settings.smooth, 11)
        self.assertEqual(settings.adf_model, "Project model")
        self.assertEqual(settings.plot_line_1, "#123456")
        self.assertEqual(settings.polar_azimuth_line_1_color, "#123456")
        after = self.window.current_project().to_dict()
        self.assertEqual(after.pop("active_preset"), "Preset A")
        before.pop("active_preset")
        self.assertEqual(after, before)
        self.assertEqual(self.window.preset_store.load_presets()["Preset A"], original_preset)
        self.assertTrue(self.window.has_unsaved_project_changes())
        self.window.save_project_changes()
        self.assertEqual(self.window.project_store.load_project(self.project.slug).active_preset, "Preset A")

    def test_shared_presets_can_be_selected_without_a_project(self) -> None:
        self._select_preset("Preset A", {"smooth": 11})
        self.window.project_combo.setCurrentIndex(-1)
        self.window.preset_combo.setCurrentIndex(self.window.preset_combo.findData("Preset A"))
        self.assertEqual(self.window.current_preset_name(), "Preset A")
        self.assertFalse(self.window.preset_apply_button.isEnabled())
        self.assertTrue(self.window.preset_new_action.isEnabled())
        self.assertTrue(self.window.preset_rename_action.isEnabled())
        self.window.preset_editor.beam_smooth.setValue(15)
        self.window.preset_save_button.click()
        self.assertEqual(self.window.preset_store.load_presets()["Preset A"]["smooth"], 15)

    def test_preset_draft_survives_navigation_and_guards_switching(self) -> None:
        self._select_preset("First", {"smooth": 11})
        self._select_preset("Second", {"smooth": 12})
        combo = self.window.preset_combo
        editor = self.window.preset_editor
        editor.beam_smooth.setValue(15)

        self.window.desk_nav.button(DeskPage.PRESETS).click()
        self.window._show_document_tab()
        self.window.desk_nav.button(DeskPage.PRESETS).click()
        self.assertEqual(editor.beam_smooth.value(), 15)
        self.assertFalse(self.window.has_unsaved_project_changes())

        for answer in (QMessageBox.Cancel, QMessageBox.Save):
            with mock.patch.object(QMessageBox, "question", return_value=answer):
                combo.setCurrentIndex(combo.findData("First"))
            if answer == QMessageBox.Cancel:
                self.assertEqual(combo.currentData(), "Second")
                self.assertEqual(editor.beam_smooth.value(), 15)
                self.assertEqual(self.window.preset_store.load_presets()["Second"]["smooth"], 12)
        self.assertEqual(editor.beam_smooth.value(), 11)
        self.assertEqual(self.window.preset_store.load_presets()["Second"]["smooth"], 15)
        self.assertFalse(self.window.preset_save_button.isEnabled())

        editor.beam_smooth.setValue(16)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Discard):
            combo.setCurrentIndex(combo.findData("Second"))
        self.assertEqual(self.window.preset_store.load_presets()["First"]["smooth"], 11)
        self.assertEqual(editor.beam_smooth.value(), 15)

    def test_preset_draft_guards_close_and_import_replacement(self) -> None:
        self._select_preset("Preset A", {"smooth": 11})
        editor = self.window.preset_editor
        editor.beam_smooth.setValue(15)
        with mock.patch.object(QMessageBox, "question", return_value=QMessageBox.Cancel):
            self.assertFalse(self.window.close())
        self.assertEqual(editor.beam_smooth.value(), 15)

        import_file = Path(self.temp_dir.name) / "replacement.json"
        import_file.write_text(json.dumps({"Preset A": {"smooth": 18}}), encoding="utf-8")
        for answer in (QMessageBox.Cancel, QMessageBox.Discard):
            with (
                mock.patch.object(studio_module.QFileDialog, "getOpenFileName", return_value=(str(import_file), "")),
                mock.patch.object(QMessageBox, "question", side_effect=[QMessageBox.Yes, answer]),
                mock.patch.object(QMessageBox, "information"),
            ):
                self.window.import_presets()
            if answer == QMessageBox.Cancel:
                self.assertEqual(editor.beam_smooth.value(), 15)
                self.assertEqual(self.window.preset_store.load_presets()["Preset A"]["smooth"], 11)
        self.assertEqual(editor.beam_smooth.value(), 18)
        self.assertEqual(self.window.preset_store.load_presets()["Preset A"]["smooth"], 18)
        self.assertFalse(self.window.preset_save_button.isEnabled())

    def test_save_as_saves_draft_without_changing_original_or_project(self) -> None:
        self.assertFalse(self.window.preset_save_as_button.isEnabled())
        self.assign_preset("Base", smooth=13)
        self.window.save_project_changes()
        editor = self.window.preset_editor
        editor.beam_smooth.setValue(17)
        editor.pdf_metadata_author.setText("Variant author")
        editor.gain_legend_labels.setText("Horizontal, Vertical")
        draft = editor.values()
        with (
            mock.patch.object(studio_module.QInputDialog, "getText", return_value=(" Variant ", True)),
            mock.patch.object(QMessageBox, "question") as prompt,
        ):
            self.window.preset_save_as_button.click()
        prompt.assert_not_called()
        saved = self.window.preset_store.load_presets()
        self.assertEqual(saved["Base"], {"smooth": 13})
        self.assertEqual(saved["Variant"], draft)
        self.assertEqual(self.window.current_preset_name(), "Variant")
        self.assertEqual(editor.values(), draft)
        self.assertFalse(self.window.preset_save_button.isEnabled())
        self.assertEqual(self.window.project_active_preset, "Base")
        self.assertEqual(self.window.current_preset_settings().smooth, 13)
        self.assertFalse(self.window.has_unsaved_project_changes())

    def test_save_as_preserves_draft_on_cancel_name_conflict_or_write_failure(self) -> None:
        self._select_preset("Base", {"smooth": 13})
        self.window.preset_editor.beam_smooth.setValue(17)
        # The storage format treats "presets" as the collection key.
        responses = [("Variant", False), ("  ", True), ("base", True), ("presets", True)]
        with (
            mock.patch.object(studio_module.QInputDialog, "getText", side_effect=responses),
            mock.patch.object(QMessageBox, "information") as conflict,
            mock.patch.object(QMessageBox, "warning") as failure,
        ):
            for _ in responses:
                self.window.preset_save_as_button.click()
                self.assertEqual(self.window.current_preset_name(), "Base")
                self.assertEqual(self.window.preset_editor.beam_smooth.value(), 17)
                self.assertTrue(self.window.preset_save_button.isEnabled())
        conflict.assert_called_once()
        failure.assert_called_once()
        self.assertEqual(self.window.preset_store.load_presets(), {"Base": {"smooth": 13}})

    def test_duplicate_preset_is_independent_and_can_be_linked(self) -> None:
        self.assign_preset("Base", smooth=13)
        self.window.save_project_changes()
        with mock.patch("antenna_toolkit_studio.QInputDialog.getText", return_value=("Variant", True)):
            self.window.preset_duplicate_action.trigger()
        self.assertEqual(self.window.project_active_preset, "Base")
        self.window.preset_editor.beam_smooth.setValue(17)
        self.window.preset_save_button.click()
        self.assertEqual(self.window.current_preset_settings().smooth, 13)
        with mock.patch.object(self.window, "_preview_preset_changes", return_value=True):
            self.window.preset_apply_button.click()
        self.assertEqual(self.window.current_preset_settings().smooth, 17)
        self.assertEqual(self.window.preset_store.load_presets()["Base"], {"smooth": 13})

    def test_preset_rename_relinks_projects_and_delete_protects_in_use_preset(self) -> None:
        self.assign_preset("Base", smooth=13)
        self.window.save_project_changes()
        with mock.patch.object(QMessageBox, "information") as message:
            self.window.delete_preset()
        message.assert_called_once()
        with mock.patch("antenna_toolkit_studio.QInputDialog.getText", return_value=("Renamed", True)):
            self.window.rename_preset()
        self.assertEqual(self.window.current_preset_settings().smooth, 13)
        self.assertEqual(self.window.project_active_preset, "Renamed")
        self.assertEqual(self.window.project_store.load_project(self.project.slug).active_preset, "Renamed")
        self.assertNotIn("Base", self.window.preset_store.load_presets())
        self.assertFalse(self.window.has_unsaved_project_changes())

    def test_saving_preset_migrates_unopened_projects_before_replacing_values(self) -> None:
        self._select_preset("Preset A", {"smooth": 7})
        for name, smooth in (("matching", 7), ("custom", 9)):
            self.window.project_store.save_project(ProjectRecord(
                name=name, slug=name, schema_version=8, active_preset="Preset A",
                settings={"smooth": smooth, "adf_model": "Project model"},
            ))
        self.window.preset_editor.beam_smooth.setValue(13)
        self.window.preset_save_button.click()
        self.window.refresh_project_list(select_slug="matching")
        self.assertEqual(self.window.current_preset_settings().smooth, 13)
        self.window.refresh_project_list(select_slug="custom")
        self.assertEqual(self.window.current_preset_settings().smooth, 9)
        migrated = self.window.project_store.load_project("custom")
        self.assertNotEqual(migrated.active_preset, "Preset A")
        self.assertEqual(migrated.settings, {"adf_model": "Project model"})
        self.assertEqual(self.window.preset_store.load_presets()[migrated.active_preset]["smooth"], 9)

    def test_opening_legacy_project_moves_embedded_settings_into_a_variant(self) -> None:
        self._select_preset("Preset A", {"smooth": 9})
        legacy = ProjectRecord(
            name="Legacy", slug="legacy", schema_version=7, active_preset="Preset A",
            settings={"smooth": 19}, presets={"Preset A": {"smooth": 7, "adf_model": "Legacy model"}},
        )
        self.window.project_store.save_project(legacy)
        self.window.refresh_project_list(select_slug=legacy.slug)
        self.assertEqual(self.window.current_preset_settings().smooth, 7)
        self.assertEqual(self.window.adf_model.text(), "Legacy model")
        self.assertEqual(self.window.preset_store.load_presets()["Preset A"]["smooth"], 9)
        migrated = self.window.project_store.load_project(legacy.slug)
        self.assertGreater(migrated.schema_version, 8)
        self.assertEqual(migrated.settings, {"adf_model": "Legacy model"})
        self.assertEqual(migrated.presets, {})
        self.assertFalse(self.window.has_unsaved_project_changes())

    def test_project_bundle_retains_preset_without_overwriting_local_preset(self) -> None:
        self.assign_preset("Shared", smooth=13)
        self.window.save_project_changes()
        bundle = Path(self.temp_dir.name) / "portable.zip"
        with (
            mock.patch.object(studio_module.QFileDialog, "getSaveFileName", return_value=(str(bundle), "")),
            mock.patch.object(QMessageBox, "information"),
        ):
            self.window.export_project_bundle()
        self.window.global_presets["Shared"] = {"smooth": 21}
        self.window.preset_store.save_preset("Shared", {"smooth": 21})
        with (
            mock.patch.object(studio_module.QFileDialog, "getOpenFileName", return_value=(str(bundle), "")),
            mock.patch.object(QMessageBox, "information"),
        ):
            self.window.import_project_bundle()
        self.assertNotEqual(self.window.project_active_preset, "Shared")
        self.assertEqual(self.window.current_preset_settings().smooth, 13)
        self.assertEqual(self.window.preset_store.load_presets()["Shared"]["smooth"], 21)
        restored = self.window.project_store.load_project(self.window.active_project_slug)
        self.assertEqual(restored.presets, {})
