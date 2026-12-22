from __future__ import annotations

import pytest
from PySide6.QtCore import QTimer

from datasheet.artifacts import build_asset_record, update_artifact_manifest
from studio_dirty_state_base import *
from studio_desk import DeskPage


pytestmark = [pytest.mark.qt_slow, pytest.mark.gui_workflow]


class StudioRunWorkflowTests(StudioDirtyStateBase):
    def _choose_preset_action(self, label):
        messages = []

        def choose():
            dialog = self.app.activeModalWidget()
            messages.append((dialog.text(), dialog.informativeText()))
            for button in dialog.buttons():
                if button.text().replace("&", "") == label:
                    button.click()
                    return
            dialog.reject()

        QTimer.singleShot(0, choose)
        return messages

    def test_preset_warning_before_plot_keeps_draft_or_saves_window(self) -> None:
        self.assign_preset("Assigned", smooth2=5)
        self.window.preset_editor.plot_smooth.setValue(1)
        with (
            mock.patch.object(self.window, "_run_preflight_messages", return_value=[]),
            mock.patch.object(self.window, "_enqueue_stage") as enqueue,
        ):
            for choice, window in (("Cancel", None), ("Use saved settings", "5"), ("Save preset and continue", "1")):
                enqueue.reset_mock()
                messages = self._choose_preset_action(choice)
                self.window.run_plot()
                self.assertIn("Assigned", messages[0][0])
                if window is None:
                    enqueue.assert_not_called()
                else:
                    args = enqueue.call_args.args[1]
                    self.assertEqual(args[args.index("--smooth-window") + 1], window)
                self.assertEqual(self.window._preset_editor_is_dirty(), window != "1")
        self.assertEqual(self.window.preset_store.load_presets()["Assigned"]["smooth2"], 1)

    def test_save_preset_before_pdf_and_needed_runs_recomputes_plan(self) -> None:
        self.assign_preset("Assigned", smooth2=5)
        for action, planner, value in (
            (self.window.run_desk_datasheet, "datasheet_build_plan", 1),
            (self.window.run_needed_outputs, "_needed_rerun_stage_keys", 3),
        ):
            self.window.preset_editor.plot_smooth.setValue(value)
            seen = []

            def plan(*args, **kwargs):
                seen.append(self.window.current_preset_settings().smooth2)
                return {} if planner == "datasheet_build_plan" else []

            with mock.patch.object(self.window, planner, side_effect=plan):
                self._choose_preset_action("Save preset and continue")
                action()
            self.assertTrue(seen)
            self.assertEqual(set(seen), {value})

    def test_preset_save_failure_stops_generation(self) -> None:
        self.assign_preset("Assigned", smooth2=5)
        self.window.preset_editor.plot_smooth.setValue(1)
        with (
            mock.patch.object(self.window.preset_store, "save_preset", side_effect=OSError("Write failed")),
            mock.patch.object(QMessageBox, "warning") as warning,
            mock.patch.object(self.window, "_start_desk_batch") as start,
        ):
            self._choose_preset_action("Save preset and continue")
            self.window.run_desk_datasheet(force_pdf=True)
            warning.assert_called_once()
            start.assert_not_called()
        self.assertTrue(self.window._preset_editor_is_dirty())
        self.assertEqual(self.window.current_preset_settings().smooth2, 5)

    def test_run_with_other_preset_draft_names_both_and_cancels(self) -> None:
        self.assign_preset("Assigned", smooth2=5)
        self.window.global_presets["Other"] = {"smooth2": 7}
        self.window.refresh_preset_list(select_name="Other")
        self.window.preset_editor.plot_smooth.setValue(1)
        with mock.patch.object(self.window, "_enqueue_stage_batch") as enqueue:
            messages = self._choose_preset_action("Cancel")
            self.window.run_full()
            enqueue.assert_not_called()
        self.assertIn("Other", messages[0][0])
        self.assertIn("Assigned", messages[0][1])
        self.assertTrue(self.window._preset_editor_is_dirty())
        self.assertEqual(self.window.current_preset_settings().smooth2, 5)

    def build_step(self, label: str) -> tuple[str, str]:
        grid = self.window.desk_build_grid
        for row in range(grid.rowCount()):
            if grid.item(row, 0).text() == label:
                return grid.item(row, 1).text(), grid.item(row, 2).text()
        self.fail(f"Build step missing: {label}")

    def test_adf_metadata_and_port_labels_reach_manual_and_needed_adf_runs(self) -> None:
        source = Path(self.temp_dir.name) / "port1.ffs"
        source.write_text("ffs", encoding="ascii")
        self.window._add_ffs_files([{"path": str(source), "enabled": True, "port_label": "V"}])
        self.assign_preset(adf_manufacturer="Maker", compliance_fmin=4.9, compliance_fmax=6.1)
        self.window.adf_model.setText("Model")
        self.assertEqual(self.window.current_preset_settings().adf_model, "Model")
        self.assertEqual(self.window._stage_settings_snapshot("adf")["adf_manufacturer"], "Maker")
        with (
            mock.patch.object(self.window, "_run_preflight_passes", return_value=True),
            mock.patch.object(self.window, "_save_project_if_dirty"),
            mock.patch.object(self.window, "_enqueue_stage") as enqueue,
        ):
            self.window.run_adf()
            self.window._enqueue_stage_run_sequence(["adf"])
        self.assertEqual(enqueue.call_count, 2)
        for call in enqueue.call_args_list:
            self.assertEqual(call.args[0], "adf")
            command = call.args[1]
            self.assertEqual(command[command.index("--adf-manufacturer") + 1], "Maker")
            self.assertEqual(command[command.index("--adf-model") + 1], "Model")
            self.assertEqual(command[command.index("--adf-fmin") + 1], "4.9")
            self.assertEqual(command[command.index("--adf-fmax") + 1], "6.1")
            self.assertIn('"V"', command[command.index("--port-labels-json") + 1])

    def test_compliance_frequency_change_marks_adf_stale(self) -> None:
        self.window._stage_state("beam")["snapshot"] = self.window._current_stage_snapshot("beam")
        self.window._stage_state("adf")["snapshot"] = self.window._current_stage_snapshot("adf")
        with mock.patch.object(self.window, "_stage_output_exists", return_value=True):
            self.assertFalse(self.window._stage_is_stale("beam"))
            self.assign_preset(compliance_fmin=5.0)
            self.assertTrue(self.window._stage_is_stale("adf"))
            self.assertFalse(self.window._stage_is_stale("beam"))

    def test_invalid_compliance_frequency_range_blocks_adf_without_blocking_workbook(self) -> None:
        self.assign_preset(compliance_fmin=6.0, compliance_fmax=5.0)
        self.assertIn(
            "Set a valid compliance frequency window or clear one of its bounds.",
            self.window._run_preflight_messages(["adf"]),
        )
        self.assertFalse(any("compliance frequency window" in issue for issue in self.window._run_preflight_messages(["beam"])))

    def test_sector_preflight_requires_valid_width_and_declared_center(self) -> None:
        self.assign_preset(compliance_sector_width=10.0)

        messages = self.window._validation_messages()

        self.assertTrue(any("sector width is invalid" in message for message in messages))
        self.assertTrue(any("needs a centre f0" in message for message in messages))

    def test_run_preflight_reports_all_full_pipeline_blockers(self) -> None:
        missing_ffs = Path(self.temp_dir.name) / "missing.ffs"
        self.window._add_ffs_files([str(missing_ffs)])
        self.window._set_technical_data(str(Path(self.temp_dir.name) / "missing.xlsx"))
        self.assign_preset(shared_fmin=6.0, shared_fmax=5.0)
        self.app.processEvents()

        messages = self.window._run_preflight_messages(["beam", "extract", "plot", "vswr", "datasheet"])

        self.assertTrue(any("missing .ffs" in message for message in messages))
        self.assertTrue(any("Touchstone" in message for message in messages))
        self.assertTrue(any("Technical Data" in message for message in messages))
        self.assertTrue(any("frequency window" in message for message in messages))
        self.assertGreaterEqual(len(messages), 4)

    def test_touchstone_only_extract_uses_one_sided_frequency_window(self) -> None:
        source = Path(self.temp_dir.name) / "sample.s1p"
        source.write_text("# GHz S RI R 50\n5.5 0.1 0\n", encoding="utf-8")
        self.window._set_touchstone(str(source))
        self.assign_preset(shared_fmax=6.0)
        self.assertEqual(self.window._run_preflight_messages(["extract"]), [])
        self.assertTrue(self.window.project_run_extract_action.isEnabled())
        with mock.patch.object(self.window, "_enqueue_stage") as enqueue:
            self.window.run_extract()
        command = enqueue.call_args.args[1]
        self.assertEqual(command[command.index("--touchstone-fmax") + 1], "6.0")
        self.assertNotIn("--touchstone-fmin", command)
        self.assertNotIn("--beam-workbook", command)

    def test_frequency_window_filters_saved_radiation_selection_for_export_only(self) -> None:
        self.window._set_radiation_frequency_selection([4.9, 6.0])
        self.assign_preset(shared_fmin=5.0)
        with mock.patch.object(self.window, "_read_available_radiation_frequencies", return_value=[4.9, 6.0]):
            self.assertEqual(self.window._available_radiation_frequencies(), [6.0])
            self.assertEqual(self.window.radiation_frequencies_arg(), "6")
        self.assertEqual(self.window._project_radiation_frequencies, [4.9, 6.0])

    def test_validate_project_shows_dry_run_report(self) -> None:
        self.window._show_desk_page(DeskPage.GENERATE)
        with mock.patch("antenna_toolkit_studio.QMessageBox.information") as info:
            self.window.desk_validate_project.click()

        info.assert_called_once()
        _parent, title, report = info.call_args.args
        self.assertEqual(title, "Validate Project")
        self.assertIn("Overall preflight", report)
        self.assertIn("Stage readiness", report)
        self.assertIn("Workbook", report)

    def test_run_button_shows_preflight_warning_without_starting(self) -> None:
        with mock.patch("antenna_toolkit_studio.QMessageBox.warning") as warning:
            self.window.run_beam()

        warning.assert_called_once()
        self.assertFalse(self.window.proc.queue)
        self.assertIsNone(self.window.proc.running_cmd)

    def test_needed_rerun_prefers_latest_failed_stage(self) -> None:
        self.window.project_run_state = {
            "stages": {
                "beam": {
                    "status": "failed",
                    "last_finished_at": "2026-04-30T10:00:00Z",
                },
                "plot": {
                    "status": "failed",
                    "last_finished_at": "2026-04-30T11:00:00Z",
                },
            }
        }

        self.assertEqual(self.window._latest_failed_stage_key(), "plot")

    def test_run_needed_outputs_queues_only_needed_stages(self) -> None:
        with (
            mock.patch.object(self.window, "_needed_rerun_stage_keys", return_value=["beam", "plot"]),
            mock.patch.object(self.window, "_run_preflight_passes", return_value=True),
            mock.patch.object(self.window, "_save_project_if_dirty"),
            mock.patch.object(self.window, "_enqueue_stage") as enqueue,
        ):
            self.window.run_needed_outputs()

        self.assertEqual([call.args[0] for call in enqueue.call_args_list], ["beam", "plot"])

    def test_failed_stage_blocks_all_queued_stages(self) -> None:
        failed = ["python", "beamwidth_xlsx.py"]
        skipped = [
            ["python", "extract_data_xlsx.py"],
            ["python", "plot.py"],
        ]
        self.window._pending_stage_keys = ["extract", "plot"]

        self.window.on_proc_batch_aborted(failed, 7, skipped)

        for stage_key in ("extract", "plot"):
            state = self.window._stage_state(stage_key)
            self.assertEqual(state.get("status"), "blocked")
            self.assertEqual(state.get("blocked_by"), "beam")
        self.assertEqual(self.window._pending_stage_keys, [])
        history = self.window.project_run_state.get("history", [])
        blocked = [entry for entry in history if entry.get("action") == "blocked"]
        self.assertEqual([entry.get("stage") for entry in blocked[:2]], ["plot", "extract"])

    def test_plot_only_preflight_rejects_stale_beam_workbook(self) -> None:
        beam_output = self.window.deduced_beam_output()
        beam_output.parent.mkdir(parents=True, exist_ok=True)
        beam_output.write_text("stale workbook", encoding="utf-8")

        with mock.patch.object(self.window, "_stage_is_stale", side_effect=lambda key: key == "beam"):
            messages = self.window._run_preflight_messages(["plot"])

        self.assertIn("Rerun Workbook before generating plots because the workbook is stale.", messages)

    def test_clear_generated_files_refreshes_build_steps(self) -> None:
        ffs_path = Path(self.temp_dir.name) / "sample.ffs"
        ffs_path.write_text("ffs", encoding="utf-8")
        self.window._add_ffs_files([str(ffs_path)])
        self.window.save_project_changes()
        beam_outputs = self.window._stage_output_files("beam")
        for output in beam_outputs:
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_text("generated", encoding="utf-8")
        stage_state = self.window._stage_state("beam")
        stage_state["status"] = "success"
        stage_state["last_success_at"] = "2026-04-30T12:00:00Z"
        stage_state["snapshot"] = self.window._current_stage_snapshot("beam")

        self.window.refresh_derived_paths()
        self.app.processEvents()
        self.assertEqual(self.build_step("Far-field workbook")[0], "Reuse")

        with mock.patch("antenna_toolkit_studio.QMessageBox.question", return_value=QMessageBox.Yes):
            self.window.delete_all_outputs()
        self.app.processEvents()

        self.assertFalse(any(output.exists() for output in beam_outputs))
        self.assertEqual(self.build_step("Far-field workbook"), ("Rebuild", "Required output is missing"))

    def test_needed_rerun_combines_failed_and_stale_with_skip_summary(self) -> None:
        self.window.project_run_state = {
            "stages": {
                "beam": {
                    "status": "success",
                    "last_success_at": "2026-04-30T09:00:00Z",
                    "snapshot": self.window._current_stage_snapshot("beam"),
                },
                "plot": {
                    "status": "failed",
                    "last_finished_at": "2026-04-30T11:00:00Z",
                },
                "vswr": {
                    "status": "success",
                    "last_success_at": "2026-04-30T09:00:00Z",
                    "snapshot": self.window._current_stage_snapshot("vswr"),
                },
            }
        }
        with (
            mock.patch.object(self.window, "_stale_stage_keys", return_value=["vswr"]),
            mock.patch.object(self.window, "_stage_is_applicable", return_value=True),
            mock.patch.object(self.window, "_stage_output_exists", return_value=True),
            mock.patch.object(self.window, "_stage_is_stale", side_effect=lambda key: key == "vswr"),
        ):
            self.assertEqual(self.window._needed_rerun_stage_keys(), ["plot", "vswr"])
            summary = self.window._recovery_plan_text()

        self.assertIn("failed: Plots", summary)
        self.assertIn("stale: VSWR", summary)
        self.assertIn("skip current outputs", summary)
        self.assertIn("Workbook", summary)

    def test_old_plot_asset_snapshot_marks_plot_outputs_stale(self) -> None:
        ffs_path = Path(self.temp_dir.name) / "sample.ffs"
        ffs_path.write_text("ffs", encoding="utf-8")
        self.window._add_ffs_files([{"path": str(ffs_path), "enabled": True, "port_label": "Port 1"}])
        project_dir = self.window.project_results_dir()
        beam_output = self.window.deduced_beam_output()
        beam_output.parent.mkdir(parents=True, exist_ok=True)
        beam_output.write_text("workbook", encoding="utf-8")
        self.window._stage_state("beam")["snapshot"] = self.window._current_stage_snapshot("beam")
        stem = beam_output.stem
        for suffix in (
            "gain",
            "gain-legend",
            "beamwidth",
            "beamwidth-legend",
            "beam-efficiency",
            "beam-efficiency-legend",
        ):
            path = project_dir / f"{stem}-{suffix}.svg"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("<svg />", encoding="utf-8")
        update_artifact_manifest(project_dir, stem, gain=build_asset_record(project_dir / f"{stem}-gain.svg"))

        legacy_snapshot = dict(self.window._current_stage_snapshot("plot"))
        legacy_snapshot.pop("tool_versions", None)
        self.window._stage_state("plot").update(
            {
                "status": "success",
                "last_success_at": "2026-04-24T12:00:00+00:00",
                "snapshot": legacy_snapshot,
            }
        )

        self.assertTrue(self.window._stage_is_stale("plot"))
        self.assertEqual(self.window._stage_stale_detail("plot"), "App plot styling changed. Rerun Plots only.")
        self.window.refresh_derived_paths()
        self.app.processEvents()
        self.assertEqual(self.build_step("Radiation plots"), ("Rebuild", "Generation tools changed"))

    def test_successful_plot_and_datasheet_snapshots_include_tool_versions(self) -> None:
        ffs_path = Path(self.temp_dir.name) / "sample.ffs"
        s2p_path = Path(self.temp_dir.name) / "sample.s2p"
        technical_path = Path(self.temp_dir.name) / "technical.xlsx"
        for path, content in (
            (ffs_path, "ffs"),
            (s2p_path, "s2p"),
            (technical_path, "xlsx"),
            (self.window.deduced_beam_output(), "beam"),
            (self.window.deduced_extract_output(), "extract"),
            (self.window.deduced_datasheet_output(), "pdf"),
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding="utf-8")
        self.window._add_ffs_files([{"path": str(ffs_path), "enabled": True, "port_label": "Port 1"}])
        self.window._set_touchstone(str(s2p_path))
        self.window._set_technical_data(str(technical_path))
        for path in self.window._stage_output_files("plot"):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("<svg />", encoding="utf-8")
        project_dir = self.window.project_results_dir()
        stem = self.window.deduced_beam_output().stem
        update_artifact_manifest(project_dir, stem, gain=build_asset_record(project_dir / f"{stem}-gain.svg"))

        plot_args = [qt_module.SCRIPT_PLOT]
        self.window.on_proc_step_started(plot_args, "plot.py")
        self.window.on_proc_step_finished(plot_args, 0, None)
        plot_snapshot = self.window._stage_state("plot")["snapshot"]

        self.assertEqual(
            plot_snapshot["tool_versions"]["plot_assets"],
            studio_module.PLOT_ASSET_STYLE_VERSION,
        )
        self.assertFalse(self.window._stage_is_stale("plot"))

        datasheet_args = [qt_module.SCRIPT_DATASHEET]
        self.window.on_proc_step_started(datasheet_args, "datasheet_pdf.py")
        self.window.on_proc_step_finished(datasheet_args, 0, None)
        datasheet_snapshot = self.window._stage_state("datasheet")["snapshot"]

        self.assertEqual(
            datasheet_snapshot["tool_versions"]["plot_assets"],
            studio_module.PLOT_ASSET_STYLE_VERSION,
        )
        self.assertEqual(
            datasheet_snapshot["tool_versions"]["datasheet_render"],
            studio_module.DATASHEET_RENDER_VERSION,
        )
        self.assertFalse(self.window._stage_is_stale("datasheet"))

    def test_stage_output_files_are_cached_during_refresh(self) -> None:
        beam_output = self.window.deduced_beam_output()
        with mock.patch("antenna_toolkit_studio.stage_output_files", return_value=[beam_output]) as output_files:
            self.window._refresh_cache = {}
            self.window._refresh_cache_enabled = True
            try:
                first = self.window._stage_output_files("beam")
                second = self.window._stage_output_files("beam")
            finally:
                self.window._refresh_cache = {}
                self.window._refresh_cache_enabled = False

        self.assertEqual(first, [beam_output])
        self.assertEqual(second, [beam_output])
        output_files.assert_called_once()

    def test_project_run_and_cleanup_actions_appear_on_their_own_pages(self) -> None:
        window = self.window
        project_labels = [action.text() for action in window.project_more_menu.actions() if not action.isSeparator()]
        self.assertEqual(project_labels, [
            "Rename project", "Duplicate project", "Import bundle", "Export bundle", "Delete project",
        ])
        generate = window.desk_pages.widget(DeskPage.GENERATE)
        self.assertTrue(generate.isAncestorOf(window.desk_run_actions))
        self.assertTrue(generate.isAncestorOf(window.desk_validate_project))
        self.assertEqual([action.text() for action in window.desk_run_actions.menu().actions()], [
            "Run Full Pipeline", "Run failed/stale only", "Run stage",
        ])
        self.assertIs(window.desk_validate_project.defaultAction(), window.project_validate_action)
        self.assertFalse(window.project_run_needed_action.isEnabled())
        self.assertEqual(window.project_run_compliance_action.text(), "Compliance only")
        self.assertTrue(window.desk_pages.widget(DeskPage.OUTPUTS).isAncestorOf(window.desk_clear_outputs))
        self.assertEqual([action.text() for action in window.desk_clear_outputs.menu().actions()], [
            "Clear all generated files…", "Clear stage outputs",
        ])

    def test_generate_banner_offers_to_open_sources(self) -> None:
        self.window._show_desk_page(DeskPage.GENERATE)
        self.assertIn("Add far-field files", self.window.desk_run_detail.text())
        self.assertEqual(self.window.desk_run_action.text(), "Fix input")
        self.window.desk_run_action.click()
        self.assertEqual(self.window.desk_pages.currentIndex(), DeskPage.PROJECT_SOURCES)
        self.assertTrue(self.window.desk_pages.currentWidget().isAncestorOf(self.window.desk_sources))

    def test_invalid_adf_range_does_not_block_incremental_pdf_generation(self) -> None:
        root = Path(self.temp_dir.name)
        for name in ("sample.ffs", "sample.s1p", "technical.xlsx"):
            (root / name).write_text("sample", encoding="utf-8")
        self.window._add_ffs_files([str(root / "sample.ffs")])
        self.window._set_touchstone(str(root / "sample.s1p"))
        self.window._set_technical_data(str(root / "technical.xlsx"))

        self.assign_preset(compliance_fmin=6.0, compliance_fmax=5.0)
        self.window.flush_derived_paths_refresh()

        stage_keys = studio_module.FULL_PIPELINE_STAGE_KEYS
        blockers = self.window._run_preflight_messages(stage_keys)
        self.assertIn("compliance frequency window", blockers[0])
        self.assertFalse(self.window.project_run_full_action.isEnabled())
        self.assertFalse(self.window.project_run_adf_action.isEnabled())
        self.assertTrue(self.window.project_run_beam_action.isEnabled())
        self.assertFalse(self.window.project_run_compliance_action.isEnabled())
        self.assertTrue(self.window.project_run_vswr_action.isEnabled())
        self.assertEqual(self.window.desk_run_action.text(), "Generate PDF")
        self.assertNotIn("adf", self.window.datasheet_build_plan())
        self.assertEqual(self.build_step("NSMA ADF envelope")[0], "Setup needed")
        with mock.patch("antenna_toolkit_studio.QMessageBox.warning") as warning:
            self.window.run_full()
        self.assertIn(blockers[0], warning.call_args.args[2])

        self.window.preset_editor.compliance_fmax.setValue(7.0)
        self.window.preset_save_button.click()
        self.window.flush_derived_paths_refresh()
        self.assertEqual(self.window._run_preflight_messages(stage_keys), [])
        self.assertTrue(self.window.project_run_full_action.isEnabled())
        self.assertTrue(self.window.project_run_beam_action.isEnabled())

        self.window._set_touchstone("")
        self.assertFalse(self.window.project_run_full_action.isEnabled())
        self.assertTrue(self.window.project_run_compliance_action.isEnabled())
        self.assertFalse(self.window.project_run_datasheet_action.isEnabled())

    def test_stage_cleanup_actions_are_available_for_existing_outputs(self) -> None:
        actions = self.window.project_stage_cleanup_actions
        self.assertEqual(set(actions), {"beam", "adf", "compliance", "extract", "datasheet", "plot", "vswr"})
        self.assertFalse(any(action.isEnabled() for action in actions.values()))
        self.assertFalse(self.window.desk_clear_outputs.isEnabled())
        with mock.patch.object(self.window, "_stage_output_any_exists", side_effect=lambda key: key == "beam"):
            self.window.refresh_derived_paths()
        self.assertTrue(actions["beam"].isEnabled())
        self.assertFalse(actions["plot"].isEnabled())
        self.assertTrue(self.window.desk_clear_outputs.isEnabled())

    @pytest.mark.export_acceptance
    def test_run_full_queues_datasheet_stage_without_technical_data(self) -> None:
        ffs_path = Path(self.temp_dir.name) / "sample.ffs"
        s2p_path = Path(self.temp_dir.name) / "sample.s2p"
        ffs_path.write_text(
            "// #Frequencies\n2\nRadiated/Accepted/Stimulated Power\n0.1\n0.2\n0.3\n4.9e9\n\n0.1\n0.2\n0.3\n6.0e9\n",
            encoding="utf-8",
        )
        s2p_path.write_text("s2p", encoding="utf-8")
        self.window._add_ffs_files([{"path": str(ffs_path), "enabled": True, "port_label": "Port 1"}])
        self.window.refresh_radiation_frequency_list()
        self.window._set_radiation_frequency_selection([4.9, 6.0])
        self.window._set_touchstone(str(s2p_path))
        self.assign_preset(
            pdf_metadata_author="Pipeline Author", adf_manufacturer="Pipeline Maker",
            compliance_fmin=4.9, compliance_fmax=6.1, compliance_sector_width=90.0,
            compliance_sector_center=5.5,
            cartesian_figure_width=9.75, cartesian_figure_height=4.5, polar_figure_size=7.75,
            polar_azimuth_line_1_color="#111111", polar_azimuth_line_1_style="solid",
            polar_azimuth_line_2_color="#222222", polar_azimuth_line_2_style="dashed",
            polar_elevation_line_1_color="#333333", polar_elevation_line_1_style="dashed",
            polar_elevation_line_2_color="#444444", polar_elevation_line_2_style="solid",
        )
        self.window.adf_model.setText("Pipeline Model")
        self.app.processEvents()

        queued: list[str] = []
        queued_args: dict[str, list[str]] = {}

        def enqueue_batch(stage_commands: list[tuple[str, list[str]]]) -> None:
            for stage_key, args in stage_commands:
                queued.append(stage_key)
                queued_args.setdefault(stage_key, args)

        with (
            mock.patch.object(self.window, "_save_project_if_dirty"),
            mock.patch.object(self.window, "_enqueue_stage_batch", side_effect=enqueue_batch),
        ):
            self.window.run_full()

        self.assertEqual(queued, ["beam", "compliance", "extract", "plot", "vswr", "datasheet", "adf"])
        self.assertIn("--skip-adf", queued_args["beam"])
        self.assertEqual(queued_args["adf"][queued_args["adf"].index("--adf-manufacturer") + 1], "Pipeline Maker")
        self.assertEqual(queued_args["adf"][queued_args["adf"].index("--adf-model") + 1], "Pipeline Model")
        self.assertEqual(queued_args["adf"][queued_args["adf"].index("--adf-fmin") + 1], "4.9")
        self.assertEqual(queued_args["adf"][queued_args["adf"].index("--adf-fmax") + 1], "6.1")
        self.assertIn("--port-labels-json", queued_args["adf"])
        for key in ("beam", "adf", "compliance", "extract"):
            args = queued_args[key]
            self.assertEqual(Path(args[args.index("--ffs-cache-dir") + 1]), self.window._ffs_cache_dir)
        self.assertTrue(any(Path(arg).name == "compliance_report.py" for arg in queued_args["compliance"]))
        self.assertIn("--port-labels-json", queued_args["compliance"])
        self.assertEqual(
            queued_args["compliance"][queued_args["compliance"].index("--omit-angle-range") + 1],
            "180-180",
        )
        self.assertEqual(
            queued_args["compliance"][queued_args["compliance"].index("--fmin") + 1],
            "4.9",
        )
        self.assertEqual(
            queued_args["compliance"][queued_args["compliance"].index("--fmax") + 1],
            "6.1",
        )
        self.assertEqual(
            queued_args["compliance"][queued_args["compliance"].index("--sector-width") + 1],
            "90.0",
        )
        self.assertEqual(
            queued_args["compliance"][queued_args["compliance"].index("--sector-center") + 1],
            "5.5",
        )
        self.assertIn("--beamwidth-db-colors", queued_args["plot"])
        self.assertEqual(queued_args["plot"][queued_args["plot"].index("--cartesian-figure-width") + 1], "9.75")
        self.assertEqual(queued_args["plot"][queued_args["plot"].index("--cartesian-figure-height") + 1], "4.5")
        self.assertEqual(queued_args["plot"][queued_args["plot"].index("--polar-figure-size") + 1], "7.75")
        self.assertEqual(queued_args["plot"][queued_args["plot"].index("--polar-line-colors") + 1], "#111111,#222222,#333333,#444444")
        self.assertEqual(queued_args["plot"][queued_args["plot"].index("--polar-line-styles") + 1], "solid,dashed,dashed,solid")
        self.assertIn("--polar-port-labels-json", queued_args["plot"])
        plot_port_labels = json.loads(queued_args["plot"][queued_args["plot"].index("--polar-port-labels-json") + 1])
        self.assertIn("sample", plot_port_labels)
        self.assertEqual(plot_port_labels["sample"], "Port 1")
        self.assertEqual(queued_args["vswr"][queued_args["vswr"].index("--cartesian-figure-width") + 1], "9.75")
        self.assertEqual(queued_args["vswr"][queued_args["vswr"].index("--cartesian-figure-height") + 1], "4.5")
        self.assertIn("--template", queued_args["datasheet"])
        self.assertNotIn("--technical-data-workbook", queued_args["datasheet"])
        self.assertEqual(queued_args["datasheet"][queued_args["datasheet"].index("--project-name") + 1], self.project.name)
        self.assertEqual(Path(queued_args["datasheet"][queued_args["datasheet"].index("--template") + 1]).name, "Datasheet - RFE.pdf")
        self.assertIn("--metadata-author", queued_args["datasheet"])
        self.assertEqual(queued_args["datasheet"][queued_args["datasheet"].index("--metadata-author") + 1], "Pipeline Author")
        self.assertEqual(queued_args["datasheet"][queued_args["datasheet"].index("--cartesian-figure-width") + 1], "9.75")
        self.assertEqual(queued_args["datasheet"][queued_args["datasheet"].index("--cartesian-figure-height") + 1], "4.5")
        self.assertEqual(queued_args["datasheet"][queued_args["datasheet"].index("--polar-figure-size") + 1], "7.75")
        self.assertEqual(queued_args["datasheet"][queued_args["datasheet"].index("--radiation-frequencies-ghz") + 1], "4.9,6")

    def test_run_full_shows_progress_before_preparing_technical_data(self) -> None:
        ffs_path = Path(self.temp_dir.name) / "sample.ffs"
        s2p_path = Path(self.temp_dir.name) / "sample.s2p"
        technical_data_path = Path(self.temp_dir.name) / "technical.xlsx"
        ffs_path.write_text("ffs", encoding="utf-8")
        s2p_path.write_text("s2p", encoding="utf-8")
        technical_data_path.write_text("xlsx", encoding="utf-8")
        self.window._add_ffs_files([str(ffs_path)])
        self.window._set_touchstone(str(s2p_path))
        self.window._set_technical_data(str(technical_data_path))
        self.app.processEvents()
        observed_feedback = False

        def prepare_technical_data() -> str:
            nonlocal observed_feedback
            observed_feedback = True
            self.assertFalse(self.window.busy.isHidden())
            self.assertEqual(self.window.busy.maximum(), 0)
            self.assertEqual(self.window.run_info.text(), "Preparing full pipeline...")
            return str(technical_data_path)

        with (
            mock.patch.object(self.window, "prepare_technical_data_workbook", side_effect=prepare_technical_data),
            mock.patch.object(self.window, "_save_project_if_dirty"),
            mock.patch.object(self.window, "_enqueue_stage_batch"),
        ):
            self.window.run_full()

        self.assertTrue(observed_feedback)

    @pytest.mark.export_acceptance
    def test_run_plot_passes_beamwidth_db_colors(self) -> None:
        beam_output = self.window.deduced_beam_output()
        beam_output.parent.mkdir(parents=True, exist_ok=True)
        beam_output.write_text("xlsx", encoding="utf-8")
        ffs_path = Path(self.temp_dir.name) / "plot_sample.ffs"
        ffs_path.write_text("ffs", encoding="utf-8")
        self.window._add_ffs_files([{"path": str(ffs_path), "enabled": True, "port_label": "+45"}])
        self.assign_preset(
            beamwidth_3db_color="#aa0000", beamwidth_6db_color="#777777", beamwidth_10db_color="#111111",
            cartesian_figure_width=9.25, cartesian_figure_height=3.75, polar_figure_size=6.5,
            polar_azimuth_line_1_color="#121212", polar_azimuth_line_1_style="dashed",
            polar_azimuth_line_2_color="#232323", polar_azimuth_line_2_style="solid",
            polar_elevation_line_1_color="#343434", polar_elevation_line_1_style="solid",
            polar_elevation_line_2_color="#454545", polar_elevation_line_2_style="dashed",
        )
        self.app.processEvents()

        queued: list[str] = []
        queued_args: dict[str, list[str]] = {}

        with (
            mock.patch.object(self.window, "_stage_is_stale", return_value=False),
            mock.patch.object(self.window, "_save_project_if_dirty"),
            mock.patch.object(
                self.window,
                "_enqueue_stage",
                side_effect=lambda stage_key, args: (queued.append(stage_key), queued_args.setdefault(stage_key, args)),
            ),
        ):
            self.window.run_plot()

        self.assertEqual(queued, ["plot"])
        plot_args = queued_args["plot"]
        self.assertIn("--beamwidth-db-colors", plot_args)
        self.assertEqual(
            plot_args[plot_args.index("--beamwidth-db-colors") + 1],
            "#AA0000,#777777,#111111",
        )
        self.assertEqual(plot_args[plot_args.index("--cartesian-figure-width") + 1], "9.25")
        self.assertEqual(plot_args[plot_args.index("--cartesian-figure-height") + 1], "3.75")
        self.assertEqual(plot_args[plot_args.index("--polar-figure-size") + 1], "6.5")
        self.assertEqual(plot_args[plot_args.index("--polar-line-colors") + 1], "#121212,#232323,#343434,#454545")
        self.assertEqual(plot_args[plot_args.index("--polar-line-styles") + 1], "dashed,solid,solid,dashed")
        self.assertIn("--polar-port-labels-json", plot_args)
        port_labels = json.loads(plot_args[plot_args.index("--polar-port-labels-json") + 1])
        self.assertEqual(port_labels["plot_sample"], "+45")
        snapshot = self.window._stage_settings_snapshot("plot")
        self.assertEqual(snapshot["polar_figure_size"], 6.5)
        self.assertEqual(snapshot["polar_azimuth_line_1_color"], "#121212")
        self.assertEqual(snapshot["polar_elevation_line_2_style"], "dashed")
        self.assertEqual(self.window._current_stage_snapshot("plot")["ffs_items"][0]["port_label"], "+45")

    def test_running_progress_updates_summary_and_stage_rows(self) -> None:
        with mock.patch.object(self.window.proc, "enqueue"):
            self.window._enqueue_stage("beam", ["python", "beamwidth_xlsx.py"])
            self.window._enqueue_stage("extract", ["python", "extract_data_xlsx.py"])

        self.window.on_proc_step_started(["beamwidth_xlsx.py"], "python beamwidth_xlsx.py")
        self.window.on_proc_progress(
            {"stage": "beam", "current": 2, "total": 5, "label": "Processing sample.ffs"}
        )
        self.app.processEvents()
        self.window.flush_derived_paths_refresh()

        self.assertEqual(self.build_step("Far-field workbook"), ("Running", "2/5 | Processing sample.ffs"))
        self.assertEqual(self.window.busy.maximum(), 100)
        self.assertEqual(self.window.busy.value(), 20)
        self.assertFalse(self.window.btn_cancel.isHidden())
        self.assertFalse(not self.window.desk_run_action.isHidden())

    def test_progress_bar_is_indeterminate_until_stage_reports_numeric_progress(self) -> None:
        with mock.patch.object(self.window.proc, "enqueue"):
            self.window._enqueue_stage("beam", ["python", "beamwidth_xlsx.py"])
            self.window._enqueue_stage("extract", ["python", "extract_data_xlsx.py"])

        self.window._sync_live_progress_bar()
        self.assertEqual(self.window.busy.maximum(), 0)

        self.window.on_proc_step_started(["beamwidth_xlsx.py"], "python beamwidth_xlsx.py")
        self.assertEqual(self.window.busy.maximum(), 0)

        self.window.on_proc_progress({"stage": "beam", "current": 1, "total": 4, "label": "Processing sample.ffs"})
        self.assertEqual(self.window.busy.maximum(), 100)
        self.assertEqual(self.window.busy.value(), 12)

        self.window.on_proc_step_finished(["beamwidth_xlsx.py"], 0, None)
        self.assertEqual(self.window.busy.maximum(), 0)

    def test_stage_batch_sets_total_before_starting_first_process(self) -> None:
        commands = [
            ("beam", ["python", "beamwidth_xlsx.py"]),
            ("extract", ["python", "extract_data_xlsx.py"]),
            ("plot", ["python", "plot.py"]),
        ]

        with (
            mock.patch.object(self.window.proc, "enqueue_many") as enqueue_many,
            mock.patch.object(self.window, "refresh_derived_paths") as refresh,
        ):
            self.window._enqueue_stage_batch(commands)

        self.assertEqual(self.window._pending_stage_keys, ["beam", "extract", "plot"])
        self.assertEqual(self.window._live_run_total_stages, 3)
        enqueue_many.assert_called_once_with([args for _stage_key, args in commands])
        refresh.assert_called_once()

    def test_delete_all_outputs_action_only_clears_generated_artifacts(self) -> None:
        beam_output = self.window.deduced_beam_output()
        extract_output = self.window.deduced_extract_output()
        datasheet_output = self.window.deduced_datasheet_output()
        vswr_output = self.window.deduced_vswr_output()
        project_dir = self.window.project_results_dir()
        project_file = self.window.current_project().project_file(Path(self.temp_dir.name))
        radiation_dir = project_dir / "radiaiton pattern files"
        adf_output = radiation_dir / "adf" / f"{beam_output.stem}.adf"
        ant_output = radiation_dir / "ant_files" / f"{beam_output.stem}-5_8GHz.ant"
        linkcalc_output = radiation_dir / "linkCalc" / f"{beam_output.stem}-5.8GHz.ffs"
        netsim_output = radiation_dir / "netsim" / beam_output.stem
        legacy_ant_output = project_dir / "ant_files" / "legacy.ant"
        legacy_linkcalc_output = project_dir / "linkCalc" / "legacy.ffs"
        legacy_netsim_output = project_dir / "netsim" / "legacy"
        polar_combined_output = project_dir / "polar_combined" / f"{beam_output.stem}-polar-5_8ghz-combined.svg"
        polar_combined_legend = project_dir / "polar_combined" / f"{beam_output.stem}-polar-5_8ghz-combined-legend.svg"
        polar_az_output = project_dir / "polar_single" / "azimuth" / f"{beam_output.stem}-polar-azimuth-5_8ghz.svg"
        polar_el_output = project_dir / "polar_single" / "elevation" / f"{beam_output.stem}-polar-elevation-5_8ghz.svg"
        polar_e_plane_output = project_dir / "polar_single" / "e-plane" / f"{beam_output.stem}-polar-e-plane-5_8ghz.svg"
        polar_h_plane_output = project_dir / "polar_single" / "h-plane" / f"{beam_output.stem}-polar-h-plane-5_8ghz.svg"
        beamwidth_e_plane_output = project_dir / f"{beam_output.stem}-beamwidth-e-plane-h.svg"
        beamwidth_e_plane_legend = project_dir / f"{beam_output.stem}-beamwidth-e-plane-h-legend.svg"
        artifact_manifest = project_dir / f"{beam_output.stem}-artifacts.json"
        project_dir.mkdir(parents=True, exist_ok=True)
        for path in (
            beam_output,
            extract_output,
            datasheet_output,
            vswr_output,
            vswr_output.with_name(f"{vswr_output.stem}-legend{vswr_output.suffix}"),
            project_dir / f"{beam_output.stem}-gain.svg",
            project_dir / f"{beam_output.stem}-gain-legend.svg",
            project_dir / f"{beam_output.stem}-beamwidth.svg",
            project_dir / f"{beam_output.stem}-beamwidth-legend.svg",
            beamwidth_e_plane_output,
            beamwidth_e_plane_legend,
            project_dir / f"{beam_output.stem}-beam-efficiency.svg",
            project_dir / f"{beam_output.stem}-beam-efficiency-legend.svg",
            ant_output,
            linkcalc_output,
            netsim_output,
            adf_output,
            legacy_ant_output,
            legacy_linkcalc_output,
            legacy_netsim_output,
            polar_combined_output,
            polar_combined_legend,
            polar_az_output,
            polar_el_output,
            polar_e_plane_output,
            polar_h_plane_output,
            artifact_manifest,
        ):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("generated", encoding="utf-8")
        untouched = project_dir / "notes.txt"
        untouched.write_text("keep", encoding="utf-8")

        self.window.refresh_derived_paths()
        self.app.processEvents()
        self.assertTrue(self.window.project_delete_outputs_action.isEnabled())
        self.assertTrue(self.window.desk_clear_outputs.isEnabled())

        with mock.patch("antenna_toolkit_studio.QMessageBox.question", return_value=QMessageBox.Yes):
            self.window.delete_stage_output("beam")
            self.assertFalse(beam_output.exists())
            self.assertEqual(adf_output.read_text(encoding="utf-8"), "generated")
            self.window.delete_all_outputs()
        self.app.processEvents()

        self.assertFalse(beam_output.exists())
        self.assertFalse(extract_output.exists())
        self.assertFalse(datasheet_output.exists())
        self.assertFalse(vswr_output.exists())
        self.assertFalse(ant_output.exists())
        self.assertFalse(linkcalc_output.exists())
        self.assertFalse(netsim_output.exists())
        self.assertFalse(adf_output.exists())
        self.assertFalse(polar_combined_output.exists())
        self.assertFalse(polar_combined_legend.exists())
        self.assertFalse(polar_az_output.exists())
        self.assertFalse(polar_el_output.exists())
        self.assertFalse(polar_e_plane_output.exists())
        self.assertFalse(polar_h_plane_output.exists())
        self.assertFalse(beamwidth_e_plane_output.exists())
        self.assertFalse(beamwidth_e_plane_legend.exists())
        self.assertFalse(artifact_manifest.exists())
        self.assertFalse(radiation_dir.exists())
        self.assertFalse((project_dir / "ant_files").exists())
        self.assertFalse((project_dir / "linkCalc").exists())
        self.assertFalse((project_dir / "netsim").exists())
        self.assertFalse((project_dir / "polar_combined").exists())
        self.assertFalse((project_dir / "polar_single").exists())
        self.assertTrue(project_file.exists())
        self.assertTrue(untouched.exists())
        self.assertEqual(self.window._stage_state("beam").get("status"), "waiting")
        self.assertFalse(self.window.project_delete_outputs_action.isEnabled())
        self.assertFalse(self.window.desk_clear_outputs.isEnabled())

    def test_cancel_run_clears_live_progress(self) -> None:
        with mock.patch.object(self.window.proc, "enqueue"):
            self.window._enqueue_stage("beam", ["python", "beamwidth_xlsx.py"])

        self.window.proc.running_cmd = ["python", "beamwidth_xlsx.py"]
        self.window.on_proc_step_started(["beamwidth_xlsx.py"], "python beamwidth_xlsx.py")
        self.window.on_proc_progress(
            {"stage": "beam", "current": 1, "total": 2, "label": "Processing sample.ffs"}
        )

        with mock.patch.object(self.window.proc, "stop"):
            self.window.cancel_run()
        self.app.processEvents()

        self.assertEqual(self.window._live_run_total_stages, 0)
        self.assertEqual(self.window._live_run_completed_stages, 0)
        self.assertEqual(self.window._stage_state("beam").get("status"), "cancelled")
        self.assertNotIn("running", self.build_step("Far-field workbook")[0].lower())
        self.assertTrue(self.window.btn_cancel.isHidden())
