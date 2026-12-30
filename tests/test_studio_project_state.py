from __future__ import annotations

from PySide6.QtTest import QTest
import pytest

from studio_dirty_state_base import *


pytestmark = [pytest.mark.qt_slow, pytest.mark.gui_workflow]


class StudioProjectStateTests(StudioDirtyStateBase):
    def test_alignment_is_project_specific_and_invalidates_farfield_stages(self):
        from pipeline.commands import build_adf_command, build_beam_command, build_compliance_command

        window = self.window
        path = Path(self.temp_dir.name) / "H.ffs"
        path.write_text("test")
        window._add_ffs_files([str(path)])
        self.assign_preset(shared_fmin=4.9, shared_fmax=7.2, compliance_fmin=5.1, compliance_fmax=5.9)
        window.save_project_changes()
        self.assertFalse(window.align_boresight.isChecked())
        stages = ("beam", "extract", "plot", "datasheet", "adf", "compliance", "vswr")
        before = {key: window._stage_settings_snapshot(key) for key in stages}
        window.align_boresight.setChecked(True)
        self.app.processEvents()
        self.assertTrue(window.has_unsaved_project_changes())
        for key in stages:
            self.assertEqual(before[key] == window._stage_settings_snapshot(key), key == "vswr")
        args = dict(python_executable="python", script_path="stage.py", ffs_paths=[path],
                    context=window._build_run_context())
        for cmd in (build_beam_command(**args), build_compliance_command(**args),
                    build_adf_command(**args), window.build_extract_args()):
            index = cmd.index("--align-boresight")
            self.assertEqual(cmd[index + 1:index + 3], ["4.9", "7.2"])
        window.save_project_changes()
        self.assertTrue(window.project_store.load_project(self.project.slug).align_boresight)
        duplicate = window.project_store.duplicate_project(self.project.slug, "Duplicate")
        self.assertTrue(duplicate.align_boresight)
        window._apply_project(self.project)
        self.assertFalse(window.align_boresight.isChecked())
        window._apply_project(duplicate)
        self.assertTrue(window.align_boresight.isChecked())
        for key in ("beam", "adf", "compliance"):
            window._stage_state(key)["snapshot"] = window._current_stage_snapshot(key)
        with mock.patch.object(window, "_stage_output_exists", return_value=True):
            self.assertFalse(window._stage_is_stale("beam"))
            self.assign_preset("New", shared_fmin=5.1, shared_fmax=7.2, compliance_fmin=5.1, compliance_fmax=5.9)
            for key in ("beam", "adf", "compliance"):
                self.assertTrue(window._stage_is_stale(key))

    def test_file_pickers_start_in_the_matching_input_directories(self) -> None:
        root = Path(self.temp_dir.name)
        with (
            mock.patch.object(studio_module, "THIS_DIR", root),
            mock.patch("antenna_toolkit_studio.QFileDialog.getOpenFileNames", return_value=([], "")) as ffs,
            mock.patch("antenna_toolkit_studio.QFileDialog.getOpenFileName", return_value=("", "")) as single,
        ):
            self.window.add_ffs()
            self.window.browse_s2p()
            self.window.browse_technical_data()
        input_root = root / "Input data"
        self.assertEqual(Path(ffs.call_args.args[2]), input_root / "Far-field")
        self.assertEqual(Path(single.call_args_list[0].args[2]), input_root / "Touchstone")
        self.assertEqual(Path(single.call_args_list[1].args[2]), input_root)
        self.assertTrue((input_root / "Far-field").is_dir())
        self.assertTrue((input_root / "Touchstone").is_dir())

    def test_split_input_folders_preserve_matches_and_saved_stage_fingerprints(self) -> None:
        root = Path(self.temp_dir.name)
        far_field = root / "Input data" / "Far-field"
        touchstone = root / "Input data" / "Touchstone"
        far_field.mkdir(parents=True)
        touchstone.mkdir()
        port_file = far_field / "Example_H.ffs"
        touchstone_file = touchstone / "Example.s1p"
        port_file.write_text("sample", encoding="utf-8")
        touchstone_file.write_text("sample", encoding="utf-8")
        legacy_port = "Input data/Example_H.ffs"
        legacy_touchstone = "Input data/Example.s1p"
        snapshot = {
            "ffs_items": [{"path": legacy_port, "file": {"path": legacy_port, "size": 6}}],
            "touchstone": {"path": legacy_touchstone, "size": 6},
        }
        with mock.patch.object(studio_module, "THIS_DIR", root):
            self.assertEqual(studio_module.guess_touchstone_path("Example", [str(port_file)]), str(touchstone_file))
            updated = self.window._snapshot_with_current_input_paths(snapshot)
        self.assertEqual(updated["ffs_items"][0]["path"], "Input data/Far-field/Example_H.ffs")
        self.assertEqual(updated["ffs_items"][0]["file"]["path"], "Input data/Far-field/Example_H.ffs")
        self.assertEqual(updated["touchstone"], {"path": "Input data/Touchstone/Example.s1p", "size": 6})
        self.assertEqual(snapshot["touchstone"]["path"], legacy_touchstone)

    def test_starts_clean_and_save_button_tracks_project_changes(self) -> None:
        self.assertFalse(self.window.has_unsaved_project_changes())
        self.assertFalse(self.window.project_save_button.isEnabled())
        self.assertEqual(self.window.project_save_state_indicator.text(), "Project saved")

        self.window._add_ffs_files(["Input data/a.ffs"])
        self.app.processEvents()

        self.assertTrue(self.window.has_unsaved_project_changes())
        self.assertTrue(self.window.project_save_button.isEnabled())
        self.assertTrue(self.window.project_name.text().endswith("*"))
        self.assertEqual(self.window.project_save_state_indicator.text(), "Project has unsaved changes")

        self.window.save_project_changes()
        self.app.processEvents()

        self.assertFalse(self.window.has_unsaved_project_changes())
        self.assertFalse(self.window.project_save_button.isEnabled())
        self.assertFalse(self.window.project_name.text().endswith("*"))
        self.assertEqual(self.window.project_save_state_indicator.text(), "Project saved")

    def test_ffs_port_label_is_project_only_and_marks_dirty(self) -> None:
        ffs_path = Path(self.temp_dir.name) / "sample_H.ffs"
        ffs_path.write_text("ffs", encoding="utf-8")
        self.window._add_ffs_files([str(ffs_path)])
        self.app.processEvents()

        self.assertEqual(self.window.collect_ffs_items()[0]["port_label"], "H")
        self.window.save_project_changes()
        self.assertFalse(self.window.has_unsaved_project_changes())

        self.window.ffs_list.item(0).setSelected(True)
        self.app.processEvents()
        self.assertTrue(self.window.ffs_port_label_field.isEnabled())
        self.assertEqual(self.window.ffs_port_label_field.text(), "H")
        self.window.ffs_port_label_field.setText("Port 1")
        self.window.update_selected_ffs_port_label("Port 1")
        self.app.processEvents()

        self.assertTrue(self.window.has_unsaved_project_changes())
        self.assertEqual(self.window.collect_ffs_items()[0]["port_label"], "Port 1")
        self.assertNotIn("port_label", self.window.current_preset_settings().to_dict())

        self.window.save_project_changes()
        loaded = self.window.project_store.load_project(self.project.slug)
        self.assertEqual(loaded.ffs_items[0]["port_label"], "Port 1")

    def test_radiation_frequency_picker_is_project_only_and_marks_datasheet_stale(self) -> None:
        ffs_path = Path(self.temp_dir.name) / "sample.ffs"
        ffs_path.write_text(
            "\n".join(
                [
                    "// #Frequencies",
                    "3",
                    "Radiated/Accepted/Stimulated Power",
                    "0.1",
                    "0.2",
                    "0.3",
                    "0.3e9",
                    "",
                    "0.1",
                    "0.2",
                    "0.3",
                    "1.5e9",
                    "",
                    "0.1",
                    "0.2",
                    "0.3",
                    "3.0e9",
                ]
            ),
            encoding="utf-8",
        )
        self.window._add_ffs_files([str(ffs_path)])
        self.window.refresh_radiation_frequency_list()
        self.app.processEvents()

        self.assertEqual(self.window.radiation_unselected.count(), 2)
        self.assertEqual(self.window.radiation_selected.count(), 1)
        self.assertIsNone(self.window._project_radiation_frequencies)
        self.assertEqual(self.window.selected_radiation_frequencies(), [1.5])
        self.window.save_project_changes()
        self.assertNotIn("radiation_pattern_frequencies_ghz", self.window.current_preset_settings().to_dict())
        initial_snapshot = self.window._current_stage_snapshot("datasheet")

        self.window._show_document_tab()
        self.window.show()
        self.app.processEvents()
        available = self.window.radiation_unselected
        QTest.mouseClick(available.viewport(), Qt.LeftButton, pos=available.visualItemRect(available.item(0)).center())
        self.app.processEvents()

        self.assertTrue(self.window.has_unsaved_project_changes())
        self.assertEqual(self.window.selected_radiation_frequencies(), [0.3, 1.5])
        self.assertNotEqual(initial_snapshot["radiation_pattern_frequencies_ghz"], self.window._current_stage_snapshot("datasheet")["radiation_pattern_frequencies_ghz"])
        self.window.save_project_changes()
        loaded = self.window.project_store.load_project(self.project.slug)
        self.assertEqual(loaded.radiation_pattern_frequencies_ghz, [0.3, 1.5])
        selected = self.window.radiation_selected
        selected.setCurrentRow(0)
        selected.setFocus()
        QTest.keyClick(selected, Qt.Key_Space)
        self.assertEqual(self.window.selected_radiation_frequencies(), [1.5])
        self.window.radiation_clear_button.click()
        self.assertEqual(self.window.radiation_frequencies_arg(), "")
        self.assertIn("omit radiation patterns", self.window.radiation_frequency_state_label.text())
        self.window.save_project_changes()
        self.assertEqual(self.window.project_store.load_project(self.project.slug).radiation_pattern_frequencies_ghz, [])
        self.window.radiation_defaults_button.click()
        self.assertIsNone(self.window.radiation_frequencies_arg())

    def test_unavailable_radiation_selection_survives_saving(self) -> None:
        with mock.patch.object(self.window, "_available_radiation_frequencies", return_value=[5.5]):
            self.window._set_radiation_frequency_selection([5.5, 6.0])
            self.assertIn("6 GHz (unavailable)", self.window.radiation_selected.item(1).text())
            self.assertEqual(self.window.radiation_frequencies_arg(), "5.5")
            self.window.save_project_changes()
        loaded = self.window.project_store.load_project(self.project.slug)
        self.assertEqual(loaded.radiation_pattern_frequencies_ghz, [5.5, 6.0])
        with mock.patch.object(self.window, "_available_radiation_frequencies", return_value=[5.5, 6.0]):
            self.window._apply_project(loaded)
            self.assertEqual(self.window.radiation_frequencies_arg(), "5.5,6")
            self.assertEqual(self.window.radiation_selected.item(1).text(), "6 GHz")

    def test_radiation_frequency_headers_are_cached_until_file_changes(self) -> None:
        ffs_path = Path(self.temp_dir.name) / "cached.ffs"
        ffs_path.write_text("freq = 1 GHz\n", encoding="utf-8")
        self.window._add_ffs_files([str(ffs_path)])
        self.window._ffs_frequency_cache = {}

        with mock.patch("antenna_toolkit_studio.read_ffs_frequency_headers", return_value=[1.0]) as reader:
            self.assertEqual(self.window._available_radiation_frequencies(), [1.0])
            self.assertEqual(self.window._available_radiation_frequencies(), [1.0])

        reader.assert_called_once()

        ffs_path.write_text("freq = 2 GHz\nchanged\n", encoding="utf-8")
        with mock.patch("antenna_toolkit_studio.read_ffs_frequency_headers", return_value=[2.0]) as reader:
            self.assertEqual(self.window._available_radiation_frequencies(), [2.0])

        reader.assert_called_once()

    def test_ffs_frequency_header_reader_uses_frequency_field_not_power_values(self) -> None:
        ffs_path = Path(self.temp_dir.name) / "cst.ffs"
        ffs_path.write_text(
            "\n".join(
                [
                    "// CST Farfield Source File",
                    "// #Frequencies",
                    "3",
                    "",
                    "// Radiated/Accepted/Stimulated Power , Frequency",
                    "4.378965e-01",
                    "4.499397e-01",
                    "5.000000e-01",
                    "4.700000e+09",
                    "",
                    "4.816199e-01",
                    "4.947527e-01",
                    "5.000000e-01",
                    "4.800000e+09",
                    "",
                    "4.644630e-01",
                    "4.721338e-01",
                    "5.000000e-01",
                    "4.900000e+09",
                ]
            ),
            encoding="utf-8",
        )

        self.assertEqual(read_ffs_frequency_headers(ffs_path), [4.7, 4.8, 4.9])

    def test_create_project_starts_blank_until_user_saves_inputs(self) -> None:
        self.window._add_ffs_files(["Input data/a.ffs"])
        self.window._set_touchstone("Input data/a.s2p")
        self.window._set_technical_data("Input data/tech.xlsx")
        self.assign_preset(smooth=11)
        self.window.save_project_changes()
        self.app.processEvents()

        with (
            mock.patch("antenna_toolkit_studio.ProjectDialog.exec", return_value=QDialog.Accepted),
            mock.patch("antenna_toolkit_studio.ProjectDialog.project_name", return_value="Fresh Project"),
        ):
            self.window.create_project()
        self.app.processEvents()

        loaded = self.window.project_store.load_project("Fresh_Project")

        self.assertEqual(self.window.active_project_slug, "Fresh_Project")
        self.assertEqual(self.window.ffs_list.count(), 0)
        self.assertEqual(self.window.s2p_field.text(), "")
        self.assertEqual(self.window.technical_data_field.text(), "")
        self.assertEqual(loaded.ffs_items, [])
        self.assertEqual(loaded.touchstone_file, "")
        self.assertEqual(loaded.technical_data_file, "")
        self.assertEqual(loaded.presets, {})
        self.assertEqual(loaded.active_preset, "")
        self.assertEqual(loaded.settings, {"adf_model": ""})

    def test_edit_project_renames_project_and_keeps_saved_inputs(self) -> None:
        self.window._add_ffs_files(["Input data/a.ffs"])
        self.window._set_touchstone("Input data/a.s2p")
        self.window._set_technical_data("Input data/tech.xlsx")
        self.window.save_project_changes()
        project_dir = self.window.project_store.projects_dir / self.project.slug
        (project_dir / "dirty_project.xlsx").write_text("workbook", encoding="utf-8")
        self.app.processEvents()

        with (
            mock.patch("antenna_toolkit_studio.ProjectDialog.exec", return_value=QDialog.Accepted),
            mock.patch("antenna_toolkit_studio.ProjectDialog.project_name", return_value="Renamed Project"),
        ):
            self.window.edit_project()
        self.app.processEvents()

        loaded = self.window.project_store.load_project("Renamed_Project")

        self.assertEqual(self.window.active_project_slug, "Renamed_Project")
        self.assertEqual(loaded.ffs_items, [{"path": "Input data/a.ffs", "enabled": True, "port_label": ""}])
        self.assertEqual(loaded.touchstone_file, "Input data/a.s2p")
        self.assertEqual(loaded.technical_data_file, "Input data/tech.xlsx")
        self.assertTrue((self.window.project_store.projects_dir / "Renamed_Project" / "Renamed_Project.xlsx").exists())

    def test_duplicate_project_saves_dirty_project_before_copying(self) -> None:
        self.window._add_ffs_files(["Input data/a.ffs"])
        self.app.processEvents()

        with (
            mock.patch("antenna_toolkit_studio.QMessageBox.question", return_value=QMessageBox.Save),
            mock.patch("antenna_toolkit_studio.QInputDialog.getText", return_value=("Saved Copy", True)),
            mock.patch("antenna_toolkit_studio.QMessageBox.information"),
        ):
            self.window.duplicate_project()
        self.app.processEvents()

        duplicate = self.window.project_store.load_project("Saved_Copy")
        original = self.window.project_store.load_project(self.project.slug)
        self.assertEqual(original.ffs_items, [{"path": "Input data/a.ffs", "enabled": True, "port_label": ""}])
        self.assertEqual(duplicate.ffs_items, original.ffs_items)
        self.assertEqual(self.window.active_project_slug, "Saved_Copy")

    def test_export_project_can_discard_dirty_project_before_exporting(self) -> None:
        self.window._add_ffs_files(["Input data/a.ffs"])
        bundle_path = Path(self.temp_dir.name) / "dirty_project_bundle.zip"
        self.app.processEvents()

        with (
            mock.patch("antenna_toolkit_studio.QMessageBox.question", return_value=QMessageBox.Discard),
            mock.patch("antenna_toolkit_studio.QFileDialog.getSaveFileName", return_value=(str(bundle_path), "ZIP (*.zip)")),
            mock.patch.object(self.window.project_store, "export_project_bundle", wraps=self.window.project_store.export_project_bundle) as export_bundle,
            mock.patch("antenna_toolkit_studio.QMessageBox.information"),
        ):
            self.window.export_project_bundle()
        self.app.processEvents()

        export_bundle.assert_called_once()
        saved = self.window.project_store.load_project(self.project.slug)
        self.assertEqual(saved.ffs_items, [])
        self.assertTrue(self.window.has_unsaved_project_changes())
        self.assertTrue(bundle_path.exists())

    def test_import_project_cancel_keeps_dirty_project_and_skips_file_picker(self) -> None:
        self.window._add_ffs_files(["Input data/a.ffs"])
        self.app.processEvents()

        with (
            mock.patch("antenna_toolkit_studio.QMessageBox.question", return_value=QMessageBox.Cancel),
            mock.patch("antenna_toolkit_studio.QFileDialog.getOpenFileName") as open_file,
        ):
            self.window.import_project_bundle()
        self.app.processEvents()

        open_file.assert_not_called()
        self.assertTrue(self.window.has_unsaved_project_changes())
        self.assertEqual(self.window.active_project_slug, self.project.slug)

    def test_exit_prompt_can_save_or_cancel_dirty_project(self) -> None:
        self.window._add_ffs_files(["Input data/a.ffs"])
        self.app.processEvents()

        with mock.patch("antenna_toolkit_studio.QMessageBox.question", return_value=QMessageBox.Save):
            confirmed = self.window._confirm_pending_project_changes("exiting")
        self.assertTrue(confirmed)
        self.assertFalse(self.window.has_unsaved_project_changes())

        self.window._add_ffs_files(["Input data/b.ffs"])
        self.app.processEvents()

        with mock.patch("antenna_toolkit_studio.QMessageBox.question", return_value=QMessageBox.Cancel):
            confirmed = self.window._confirm_pending_project_changes("exiting")
        self.assertFalse(confirmed)
        self.assertTrue(self.window.has_unsaved_project_changes())

    def test_startup_restores_last_active_project(self) -> None:
        temp_root = tempfile.TemporaryDirectory()
        root = Path(temp_root.name)
        state_path = root / ".nova_qt_studio_state.json"
        project_store = ProjectStore(root)
        project = ProjectRecord(
            name="Restored Project",
            slug="restored_project",
            settings={},
            presets={},
            active_preset="",
            run_state={},
        )
        project_store.save_project(project)
        state_path.write_text(json.dumps({"active_project": project.slug, "theme": "dark"}), encoding="utf-8")

        with (
            mock.patch.object(studio_module, "THIS_DIR", root),
            mock.patch.object(studio_module, "STATE_FILE", state_path),
        ):
            restored = studio_module.ModernMainWindow()
            self.app.processEvents()
            try:
                self.assertEqual(restored.active_project_slug, project.slug)
                self.assertEqual(restored.project_combo.currentData(), project.slug)
            finally:
                with mock.patch("antenna_toolkit_studio.QMessageBox.question", return_value=QMessageBox.Discard):
                    restored.close()
        temp_root.cleanup()

    def test_legacy_preset_directory_does_not_restore_changed_or_deleted_presets(self) -> None:
        root = Path(self.temp_dir.name)
        state = qt_module.Persist(root / "app-state.json")
        legacy = qt_module.PresetFileStore(root / "Legacy")
        shared = qt_module.PresetFileStore(root / "Shared", [legacy.directory])
        legacy.save_preset("Example", {"smooth": 6})
        self.assertEqual(shared.migrate_from_state(state)["Example"]["smooth"], 6)

        shared.save_preset("Example", {"smooth": 12})
        self.assertEqual(shared.migrate_from_state(state)["Example"]["smooth"], 12)
        shared.delete_preset("Example")
        self.assertEqual(shared.migrate_from_state(state), {})

    def test_state_file_migrates_from_legacy_workspace_location(self) -> None:
        temp_root = tempfile.TemporaryDirectory()
        appdata_root = tempfile.TemporaryDirectory()
        legacy_path = Path(temp_root.name) / ".nova_qt_studio_state.json"
        legacy_path.write_text(json.dumps({"ui_presets": {"Preset A": {"smooth": 7}}}), encoding="utf-8")

        with mock.patch.dict(os.environ, {"APPDATA": appdata_root.name}, clear=False):
            state_path = qt_module.resolve_state_file(".nova_qt_studio_state.json", legacy_path)

        self.assertTrue(state_path.exists())
        store = qt_module.Persist(state_path)
        with mock.patch.object(qt_module, "THIS_DIR", Path(temp_root.name)):
            preset_store = qt_module.PresetFileStore(
                qt_module.preset_storage_dir(state_path),
                qt_module.legacy_preset_storage_dirs(state_path),
            )
            migrated = preset_store.migrate_from_state(store)

        self.assertEqual(migrated["Preset A"]["smooth"], 7)
        self.assertEqual(store.get("ui_presets", {}), {})

        temp_root.cleanup()
        appdata_root.cleanup()

    def test_persist_skips_unchanged_writes(self) -> None:
        state_path = Path(self.temp_dir.name) / "state.json"
        store = qt_module.Persist(state_path)

        with mock.patch.object(store, "save", wraps=store.save) as save:
            store.set("theme", "light")
            store.set("theme", "light")
            store.set("theme", "dark")

        self.assertEqual(save.call_count, 2)
        self.assertEqual(store.get("theme"), "dark")
