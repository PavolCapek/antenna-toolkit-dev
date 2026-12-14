from pathlib import Path
from threading import Event
from unittest.mock import patch

import pytest

import netsim_export
from antenna_toolkit_studio import StepperField, TrimmedDoubleSpinBox
from studio_desk import DeskPage
from studio_dirty_state_base import StudioDirtyStateBase
from studio_netsim import NetSimPage
from studio_support import Persist
from test_netsim_export import write_beams, write_source


pytestmark = [pytest.mark.qt_slow, pytest.mark.gui_workflow]


class NetSimTests(StudioDirtyStateBase):
    def choose(self, *paths):
        page = self.window.netsim_page
        with patch("studio_netsim.QFileDialog.getOpenFileNames", return_value=(
            list(map(str, paths)), "",
        )) as dialog:
            page.add.click()
            assert Path(dialog.call_args.args[2]).parts[-2:] == ("Input data", "Far-field")
        with patch("studio_netsim.QFileDialog.getExistingDirectory", return_value=str(self.out)):
            page.browse.click()

    def setUp(self):
        super().setUp()
        self.root = Path(self.temp_dir.name)
        self.out = self.root / "output"
        self.out.mkdir()
        self.page = self.window.netsim_page

    def wait_for_export(self):
        assert self.page.worker.wait(10000)
        self.app.processEvents()
        assert self.page.worker is None

    def test_export_without_a_project(self):
        self.window._reset_to_default_state()
        self.window.desk_nav.button(DeskPage.NETSIM).click()
        assert self.window.statusBar().isHidden()
        self.choose(write_source(self.root / "solo.ffs", {5: 1}))
        self.page.export.click()
        self.wait_for_export()
        assert [p.name for p in self.out.iterdir()] == ["solo"]
        assert self.page.grid.item(0, 6).text() == "Review"
        assert "1 exported for review" in self.page.status.text()
        self.page.grid.selectRow(0)
        assert "Forward loss 1.000 dB" in self.page.details.toPlainText()
        assert not self.window.active_project_slug
        self.window.desk_nav.button(DeskPage.PROJECT_SOURCES).click()
        assert not self.window.statusBar().isHidden()

    def test_only_selected_files_are_read_and_the_session_starts_empty(self):
        project_file = write_source(self.root / "project.ffs", {5: 0})
        self.window._add_ffs_files([str(project_file)])
        removed = write_source(self.root / "removed.ffs", {5: 0})
        failed = write_beams(self.root / "failed.ffs", {5: 5})
        chosen = write_beams(self.root / "chosen.ffs", {4: 5, 5: 0})
        page = self.page
        with (
            patch("netsim_export.read_ffs_blocks", wraps=netsim_export.read_ffs_blocks) as read,
            patch("netsim_export.read_source_frame", wraps=netsim_export.read_source_frame) as axes,
            patch.object(self.window, "refresh_derived_paths") as refresh,
        ):
            self.window.desk_nav.button(DeskPage.NETSIM).click()
            refresh.assert_not_called()
            assert page.paths == [] and not page.export.isEnabled()
            self.choose(removed, chosen)
            page.clear.click()
            assert not page.paths and page.grid.rowCount() == 0
            self.choose(removed, failed, failed)
            self.choose(chosen)
            assert page.grid.rowCount() == 3
            page.grid.selectRow(0)
            page.remove.click()
            assert page.paths == [failed, chosen]
            page.minimum.setValue(5)
            page.maximum.setValue(4)
            assert not page.export.isEnabled()
            page.maximum.setValue(6)
            assert not axes.called and not read.called
            page.export.click()
            self.wait_for_export()
            for probe in (read, axes):
                assert [call.args[0] for call in probe.call_args_list] == [failed, chosen]
        assert [p.name for p in self.out.iterdir()] == ["chosen"]
        assert page.grid.item(0, 5).text() == "Skipped"
        assert "5 GHz" in page.grid.item(0, 5).toolTip()
        assert page.grid.item(1, 5).text() == "Exported"
        assert page.grid.item(0, 6).text() == "Misaligned"
        assert page.grid.item(1, 6).text() == "Aligned"
        page.grid.selectRow(0)
        assert "−3 dB +5.00°" in page.details.toPlainText()
        assert "−6 dB +5.00°" in page.details.toPlainText()
        assert page.grid.item(1, 2).text() == "1"
        assert self.window.selected_ffs() == [str(project_file)]
        reopened = NetSimPage(
            Persist(self.window.store.path), page.cache_dir, page.picker_dir,
            StepperField(TrimmedDoubleSpinBox()), StepperField(TrimmedDoubleSpinBox()),
        )
        assert (reopened.minimum.value(), reopened.maximum.value()) == (5, 6)
        assert reopened.folder == str(self.out)
        assert reopened.paths == [] and reopened.grid.rowCount() == 0
        reopened.deleteLater()

    def test_cancellation_prevents_starting_the_next_file(self):
        self.choose(self.root / "a.ffs", self.root / "b.ffs")
        started, release = Event(), Event()

        def wait_until_cancelled(*args):
            started.set()
            release.wait(5)
            return netsim_export.ExportResult("Cancelled")

        with patch("studio_netsim.export_file", side_effect=wait_until_cancelled) as run:
            self.page.export.click()
            try:
                assert started.wait(3)
                assert not self.page.add.isEnabled()
                self.page.cancel.click()
            finally:
                release.set()
            self.wait_for_export()
            assert run.call_count == 1
        assert self.page.export.isEnabled()
        assert [self.page.grid.item(row, 5).text() for row in (0, 1)] == ["Cancelled", "Cancelled"]
