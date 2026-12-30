from __future__ import annotations

import os
from pathlib import Path
from threading import Event
from unittest import mock

import fitz
import pandas as pd
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from datasheet.artifacts import build_asset_record, update_artifact_manifest
from studio_dirty_state_base import StudioDirtyStateBase
from studio_desk import DeskPage
from studio_run import DATASHEET_STAGES
from studio_runtime import GoogleSheetDownloadError


pytestmark = [pytest.mark.qt_slow, pytest.mark.gui_workflow]


class GenerationDeskTests(StudioDirtyStateBase):
    def configure_sources(self) -> Path:
        root = Path(self.temp_dir.name)
        paths = {kind: root / name for kind, name in (
            ("far-field", "AT_H.ffs"), ("touchstone", "AT.s2p"), ("technical", "Technical.xlsx"),
        )}
        for path in paths.values():
            path.touch()
        self.window._add_ffs_files([str(paths["far-field"])])
        self.window._set_touchstone(str(paths["touchstone"]))
        self.window._set_technical_data(str(paths["technical"]))
        return paths["technical"]

    def test_build_plan_reuses_vswr_and_skips_standalone_compliance(self) -> None:
        self.configure_sources()
        with (
            mock.patch.object(self.window, "_stage_output_exists", return_value=True),
            mock.patch.object(self.window, "_stage_is_stale", side_effect=lambda key: key in {"beam", "compliance"}),
        ):
            plan = self.window.datasheet_build_plan()

        assert list(plan) == ["beam", "extract", "plot", "datasheet"]
        assert plan["extract"] == "Rebuild after Workbook"

    def test_generate_pdf_with_technical_data_cleared(self) -> None:
        self.configure_sources()
        window = self.window
        window._technical_sheet_override = "Technical Data"
        previous = window._current_stage_snapshot("datasheet")
        window.clear_technical_data_button.click()
        assert not window.selected_technical_data()
        assert not window._technical_sheet_override
        assert window._current_stage_snapshot("datasheet") != previous
        assert window._stage_is_applicable("datasheet")
        assert not window._run_preflight_issues(list(DATASHEET_STAGES))
        assert window.project_run_full_action.isEnabled()
        assert window.desk_source_checks[2].text() == "Technical data omitted"

        with mock.patch.object(window, "_enqueue_stage_batch") as enqueue:
            window._show_desk_page(DeskPage.GENERATE)
            assert window.desk_run_action.text() == "Generate PDF"
            window.desk_run_action.click()
        commands = dict(enqueue.call_args.args[0])
        assert list(commands) == list(DATASHEET_STAGES)
        assert "--reuse-unchanged" in commands["plot"]
        assert "--technical-data-workbook" not in commands["datasheet"]
        assert "--technical-data-sheet" not in commands["datasheet"]
        assert commands["datasheet"][commands["datasheet"].index("--project-name") + 1] == self.project.name
        assert not window.project_store.load_project(self.project.slug).technical_data_file

    def test_retry_resumes_at_failed_plot_and_finishes_pdf(self) -> None:
        workbook = self.configure_sources()
        self.window.deduced_beam_output().touch()
        self.window.deduced_extract_output().touch()
        self.window._stage_state("plot")["status"] = "failed"
        self.window._stage_state("datasheet")["status"] = "blocked"
        with (
            mock.patch.object(self.window, "_stage_output_exists", return_value=True),
            mock.patch.object(self.window, "_stage_is_stale", return_value=False),
            mock.patch.object(self.window, "prepare_technical_data_workbook", return_value=str(workbook)),
            mock.patch.object(self.window, "_enqueue_stage_batch") as enqueue,
        ):
            self.window._show_desk_page(DeskPage.GENERATE)
            assert self.window.desk_run_action.text() == "Retry failed step"
            self.window.desk_run_action.click()

        commands = dict(enqueue.call_args.args[0])
        assert list(commands) == ["plot", "datasheet"]
        assert "--reuse-unchanged" in commands["plot"]

    def test_legacy_beam_outputs_stay_current_and_adf_model_edit_only_queues_adf(self) -> None:
        self.configure_sources()
        window = self.window
        for key in DATASHEET_STAGES:
            for path in window._stage_output_files(key):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        update_artifact_manifest(
            window.project_results_dir(), window.deduced_beam_output().stem,
            gain=build_asset_record(window._stage_output_files("plot")[0]),
        )
        for key in DATASHEET_STAGES:
            window._stage_state(key).update(status="success", snapshot=window._current_stage_snapshot(key))
        legacy = window._stage_state("beam")["snapshot"]
        legacy_adf = window.project_run_state["stages"].pop("adf")["snapshot"]
        legacy["settings"].update(legacy_adf["settings"])
        legacy["tool_versions"].update(legacy_adf["tool_versions"])
        window.refresh_derived_paths()
        assert window.datasheet_build_plan() == {}

        window.adf_model.setText("Different model")
        window.flush_derived_paths_refresh()
        assert list(window.datasheet_build_plan()) == ["adf"]
        assert window._needed_rerun_stage_keys() == ["adf"]
        assert not window._desk_pdf_stale
        assert window.desk_run_action.text() == "Build ADF envelope"
        with mock.patch.object(window, "_enqueue_stage_batch") as enqueue:
            window.desk_run_action.click()
        (key, command), = enqueue.call_args.args[0]
        assert key == "adf"
        assert command[command.index("--adf-model") + 1] == "Different model"

    def test_unlabeled_beamwidth_planes_keep_new_and_existing_pdfs_current(self) -> None:
        self.configure_sources()
        window = self.window
        root = window.project_results_dir()
        stem = window.deduced_beam_output().stem
        for key in DATASHEET_STAGES:
            for path in window._stage_output_files(key):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        planes = [root / f"{stem}-beamwidth-{plane}-plane.svg" for plane in ("e", "h")]
        records = []
        for plane in planes:
            legend = plane.with_stem(f"{plane.stem}-legend")
            plane.touch()
            legend.touch()
            records.append(build_asset_record(plane, legend_path=legend))
        update_artifact_manifest(root, stem, beamwidth_planes=records)
        pdf = window.deduced_datasheet_output()
        pdf.touch()
        for key in DATASHEET_STAGES:
            window._stage_state(key).update(status="success", snapshot=window._current_stage_snapshot(key))
        window.refresh_derived_paths()
        assert window.datasheet_build_plan() == {}
        assert not window._desk_pdf_stale
        assert all(("Plot", plane, "Ready") in window._desk_output_signature for plane in planes)

        snapshot = window._stage_state("datasheet")["snapshot"]
        outputs = snapshot["plot_outputs"]
        snapshot["plot_outputs"] = [asset for asset in outputs if Path(asset["path"]).name not in {p.name for p in planes}]
        assert len(snapshot["plot_outputs"]) == len(outputs) - 2
        assert window.datasheet_build_plan() == {}

        newer = pdf.stat().st_mtime_ns + 2_000_000_000
        os.utime(planes[0], ns=(newer, newer))
        assert list(window.datasheet_build_plan()) == ["datasheet"]
        planes[0].unlink()
        assert list(window.datasheet_build_plan()) == ["plot", "datasheet"]

    def test_missing_manifest_plot_is_rebuilt_before_pdf_retry(self) -> None:
        self.configure_sources()
        window = self.window
        project_dir = window.project_results_dir()
        stem = window.deduced_beam_output().stem
        for key in DATASHEET_STAGES:
            for path in window._stage_output_files(key):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
        polar = project_dir / "polar_single" / "azimuth" / f"{stem}-polar-azimuth-5.500-GHz.svg"
        polar.parent.mkdir(parents=True)
        polar.touch()
        update_artifact_manifest(
            project_dir, stem,
            gain=build_asset_record(project_dir / f"{stem}-gain.svg"),
            polar_single=[build_asset_record(polar, plane="azimuth", frequency_ghz=5.5)],
        )
        for key in DATASHEET_STAGES:
            window._stage_state(key).update(status="success", snapshot=window._current_stage_snapshot(key))
        window.refresh_derived_paths()
        assert window.datasheet_build_plan() == {}

        polar.unlink()
        window.refresh_derived_paths()
        assert list(window.datasheet_build_plan()) == ["plot", "datasheet"]
        assert window._needed_rerun_stage_keys() == ["plot", "datasheet"]
        assert window.desk_review_button.isEnabled()
        with mock.patch.object(window, "_enqueue_stage_batch") as enqueue:
            window.run_desk_datasheet()
        assert [key for key, _args in enqueue.call_args.args[0]] == ["plot", "datasheet"]

    def test_manual_compliance_appears_in_the_single_build_table(self) -> None:
        self.configure_sources()
        window = self.window
        with mock.patch.object(window.proc, "enqueue") as enqueue:
            window.project_run_compliance_action.trigger()
        command = enqueue.call_args.args[0]
        assert window.desk_build_grid.rowCount() == len(DATASHEET_STAGES) + 1
        assert window.desk_build_grid.item(1, 0).text() == "Standards compliance"
        assert window.desk_build_grid.item(1, 1).text() == "Waiting"
        window.on_proc_step_started(command, "Compliance")
        assert window.desk_build_grid.item(1, 1).text() == "Running"
        window.on_proc_step_finished(command, 0, None)
        assert window.desk_build_grid.item(1, 1).text() == "Done"
        assert "compliance" not in window.datasheet_build_plan()

    def test_preparation_failure_is_reported_in_console_and_banner(self) -> None:
        self.configure_sources()
        with mock.patch.object(
            self.window, "prepare_technical_data_workbook", side_effect=GoogleSheetDownloadError("Invalid workbook"),
        ):
            self.window.run_desk_datasheet()
        assert "Invalid workbook" in self.window.console.toPlainText()
        assert self.window.desk_headline.text() == "Could not start generation"
        assert self.window.desk_run_action.text() == "Retry failed step"

    def test_existing_worksheet_override_is_preserved_until_source_is_reselected(self) -> None:
        workbook = self.configure_sources()
        fields = pd.DataFrame([["Product ID", "AT"]])
        with pd.ExcelWriter(workbook) as writer:
            fields.to_excel(writer, sheet_name="First", header=False, index=False)
            fields.to_excel(writer, sheet_name="Technical Data", header=False, index=False)
        self.window.refresh_derived_paths()
        source_row = self.window.desk_sources.item(0, 0)
        source_row.setCheckState(Qt.Unchecked)
        assert not self.window.selected_ffs()
        assert self.window.desk_sources.rowCount() == 1
        assert self.window.s2p_field.text().endswith("AT.s2p")
        assert self.window.desk_touchstone_state.text() == "Ready"
        self.window.save_project_changes()
        project = self.window.project_store.load_project(self.project.slug)
        assert not project.technical_data_sheet
        assert project.ffs_items[0]["enabled"] is False
        project.technical_data_sheet = "Technical Data"
        self.window._apply_project(project)
        assert self.window._technical_data_sheet_name() == "Technical Data"
        self.window.save_active_project()
        assert self.window.project_store.load_project(self.project.slug).technical_data_sheet == "Technical Data"

        fields.to_excel(workbook, sheet_name="First", header=False, index=False)
        issues = self.window._run_preflight_issues(["datasheet"])
        assert any(issue.code == "invalid_technical_data_sheet" for issue in issues)
        with mock.patch("antenna_toolkit_studio.QFileDialog.getOpenFileName", return_value=(str(workbook), "")):
            self.window.select_technical_data_button.click()
        assert not self.window._technical_data_sheet_name()
        assert all(issue.code != "invalid_technical_data_sheet" for issue in self.window._run_preflight_issues(["datasheet"]))

    def test_pdf_review_reads_previous_pdf_and_allows_its_replacement(self) -> None:
        target = self.window.deduced_datasheet_output()
        target.parent.mkdir(parents=True, exist_ok=True)
        with fitz.open() as document:
            document.new_page().insert_text((42, 42), "Specifications")
            document.new_page().insert_text((42, 42), "VSWR")
            document.set_toc([[1, "Specifications", 1], [1, "VSWR", 2]])
            document.save(target)
        self.window.review_desk_pdf()
        assert self.window.desk_pages.currentIndex() == DeskPage.OUTPUTS
        viewer = self.window.desk_pdf
        assert viewer.pages.count() == 2
        assert viewer.pages.item(1).text() == "VSWR"
        viewer.next.click()
        assert viewer.page_number.text() == "2 / 2"
        assert not viewer.paper.pixmap().isNull()
        replacement = target.with_name("replacement.pdf")
        with fitz.open() as document:
            document.new_page().insert_text((42, 42), "Updated specifications")
            document.save(replacement)
        replacement.replace(target)
        self.window.refresh_derived_paths()
        assert viewer.pages.count() == 1
        assert viewer.freshness.text() == "Out of date"

    def test_cancel_google_preparation_keeps_generation_queue_empty(self) -> None:
        workbook = self.configure_sources()
        self.window._set_technical_data("https://docs.google.com/spreadsheets/d/example/edit")
        started = Event()
        continue_download = Event()

        def prepare(_url):
            started.set()
            if not continue_download.wait(5):
                raise TimeoutError("Test download did not finish")
            return str(workbook)

        with (
            mock.patch.object(self.window, "google_sheets_auth_configured", return_value=True),
            mock.patch.object(self.window, "prepare_google_technical_data", side_effect=prepare),
            mock.patch.object(self.window, "_enqueue_stage_batch") as enqueue,
        ):
            self.window.run_desk_datasheet()
            try:
                assert started.wait(3)
                assert self.window._preparing_desk_run
                assert not self.window.project_combo.isEnabled()
                assert list(self.window._desk_run_plan) == list(DATASHEET_STAGES)
                self.window.cancel_run()
            finally:
                continue_download.set()
                for _ in range(50):
                    if not self.window._preparing_desk_run:
                        break
                    QTest.qWait(20)
            assert not self.window._preparing_desk_run
            assert self.window.project_combo.isEnabled()
            enqueue.assert_not_called()
