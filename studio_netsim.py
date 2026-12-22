"""Standalone, selection-only NetSim export page for the Generation Desk."""
from __future__ import annotations

from collections import Counter
from pathlib import Path

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QFileDialog, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from netsim_export import ExportResult, batch_names, export_file
from netsim_boresight import Alignment
from studio_desk import detail, heading, panel, set_row, table
from studio_support import display_workspace_path, open_in_file_manager


class BatchWorker(QThread):
    started_file = Signal(int)
    completed_file = Signal(int, object)

    def __init__(self, paths, folder, minimum, maximum, cache_dir, parent):
        super().__init__(parent)
        self.paths = paths.copy()
        self.folder = folder
        self.minimum = minimum
        self.maximum = maximum
        self.cache_dir = cache_dir

    def run(self):
        for row, (path, name) in enumerate(zip(self.paths, batch_names(self.paths))):
            if self.isInterruptionRequested():
                break
            self.started_file.emit(row)
            result = export_file(
                path, self.folder, name, self.minimum, self.maximum,
                self.cache_dir, self.isInterruptionRequested,
            )
            self.completed_file.emit(row, result)


class NetSimPage(QWidget):
    def __init__(self, store, cache_dir, picker_dir, lower_field, upper_field):
        super().__init__()
        self.store = store
        self.cache_dir = cache_dir
        self.picker_dir = picker_dir
        self.paths: list[Path] = []
        self.worker: BatchWorker | None = None
        self.folder = store.get("netsim_folder", "")
        self.minimum = lower_field.spinbox
        self.maximum = upper_field.spinbox

        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 10)
        layout.setSpacing(10)
        layout.addWidget(heading("NetSim Export", page=True))
        self.settings, settings_layout = panel(
            "Export settings", help_text=(
                "Both frequency limits include their endpoints. Zero leaves a limit open. "
                "Studio converts the CST axes to x′ = +Z, y′ = +Y, z′ = −X. "
                "The −3 and −6 dB beam centers are checked in both planes about φ = 0°, θ = 90°. "
                "Each plane allows 5% of its −3 dB width, limited to 1°–5°. Aligned and Review files "
                "are exported. A centered dip stays Aligned if boresight is within the −3 dB beam "
                "and opposite points in that beam match within 0.5 dB. Uncertain boundaries trigger Review. "
                "One clearly misaligned frequency skips the file. Select a row for measurements."
            ),
        )
        self.settings.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        fields = QGridLayout()
        for col, (title, key, field) in enumerate((
            ("Minimum frequency (GHz)", "netsim_min_ghz", lower_field),
            ("Maximum frequency (GHz)", "netsim_max_ghz", upper_field),
        )):
            spin = field.spinbox
            spin.setDecimals(6)
            spin.setRange(0, 1000)
            spin.setSingleStep(0.1)
            spin.setValue(float(store.get(key, 0)))
            spin.setAccessibleName(title)
            spin.valueChanged.connect(lambda value, k=key: self._set_bound(k, value))
            fields.addWidget(QLabel(title), 0, col)
            fields.addWidget(field, 1, col)
        settings_layout.addLayout(fields)
        settings_layout.addWidget(detail("Both limits apply to all selected files. Set either to 0 for no limit."))
        destination = QHBoxLayout()
        destination.addWidget(QLabel("Output folder"))
        self.destination = QLineEdit(display_workspace_path(self.folder), readOnly=True)
        self.destination.setAccessibleName("Output folder")
        self.destination.setPlaceholderText("Choose a folder for the NetSim files")
        destination.addWidget(self.destination, 1)
        self.browse = QPushButton("Browse…")
        self.browse.clicked.connect(self._browse)
        destination.addWidget(self.browse)
        settings_layout.addLayout(destination)
        layout.addWidget(self.settings)

        files, content = panel()
        actions = QHBoxLayout()
        actions.addWidget(heading("Far-field files"), 1)
        self.add = QPushButton("Add files…")
        self.add.clicked.connect(self._pick_files)
        self.remove = QPushButton("Remove selected")
        self.remove.clicked.connect(self._remove_selected)
        self.clear = QPushButton("Clear all")
        self.clear.clicked.connect(self._clear)
        for button in (self.add, self.remove, self.clear):
            actions.addWidget(button)
        content.addLayout(actions)
        self.grid = table(("File", "Range (GHz)", "Patterns", "Axes", "Max loss (dB)", "Result", "Boresight"), 0)
        self.grid.setAccessibleName("Selected far-field files and NetSim results")
        self.grid.setMinimumHeight(165)
        self.grid.horizontalHeader().setMinimumSectionSize(88)
        self.grid.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.grid.itemSelectionChanged.connect(self._selection_changed)
        content.addWidget(self.grid, 1)
        self.details = QPlainTextEdit(readOnly=True)
        self.details.setAccessibleName("Selected file details")
        self.details.setFixedHeight(116)
        self.details.hide()
        content.addWidget(self.details)
        layout.addWidget(files, 1)

        footer = QHBoxLayout()
        self.status = detail()
        footer.addWidget(self.status, 1)
        self.open_folder = QPushButton("Open output folder")
        self.open_folder.clicked.connect(lambda: open_in_file_manager(Path(self.folder)))
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.stop)
        self.export = QPushButton("Export")
        self.export.setObjectName("primaryButton")
        self.export.clicked.connect(self._start)
        for button in (self.open_folder, self.cancel, self.export):
            footer.addWidget(button)
        layout.addLayout(footer)
        self._refresh()

    def _set_bound(self, key, value):
        self.store.set(key, value)
        self._refresh()

    def _browse(self):
        folder = QFileDialog.getExistingDirectory(self, "NetSim output folder", self.folder)
        if folder:
            self.folder = folder
            self.destination.setText(display_workspace_path(folder))
            self.store.set("netsim_folder", folder)
            self._refresh()

    def _pick_files(self):
        paths, _ = QFileDialog.getOpenFileNames(
            self, "Add NetSim inputs", self.picker_dir(".ffs"), "CST Farfield (*.ffs)",
        )
        for filename in paths:
            path = Path(filename).resolve()
            if path.suffix.lower() == ".ffs" and path not in self.paths:
                self.paths.append(path)
        self._refresh()

    def _remove_selected(self):
        for row in sorted(self.grid.selectionModel().selectedRows(), key=lambda i: i.row(), reverse=True):
            del self.paths[row.row()]
        self._refresh()

    def _clear(self):
        self.paths.clear()
        self._refresh()

    def _refresh(self):
        self.grid.clearSelection()
        self.grid.setRowCount(len(self.paths))
        for row in range(len(self.paths)):
            self._show_result(row, ExportResult("Ready"))
        invalid = 0 < self.maximum.value() < self.minimum.value()
        self.export.setEnabled(bool(self.paths and self.folder and not invalid))
        self.clear.setEnabled(bool(self.paths))
        self.cancel.setEnabled(False)
        self.open_folder.setEnabled(bool(self.folder))
        self._selection_changed()
        if invalid:
            self.status.setText("Maximum frequency must be at least the minimum or 0.")
        elif not self.paths:
            self.status.setText("Add the files you want to export.")
        elif not self.folder:
            self.status.setText("Choose an output folder.")
        else:
            self.status.setText("1 file selected." if len(self.paths) == 1 else f"{len(self.paths)} files selected.")

    def _selection_changed(self):
        rows = self.grid.selectionModel().selectedRows()
        self.remove.setEnabled(bool(rows) and self.worker is None)
        self.details.setVisible(len(rows) == 1)
        if len(rows) == 1:
            row = rows[0].row()
            description = self.grid.item(row, 5).toolTip()
            checks = self.grid.item(row, 6).data(Qt.UserRole)
            self.details.setPlainText(f"{description}\n{checks}" if checks else description)

    def _show_result(self, row, result):
        frequencies = result.frequencies_ghz
        frequency_range = "—"
        if frequencies:
            frequency_range = f"{frequencies[0]:.10g}"
            if len(frequencies) > 1:
                frequency_range += f"–{frequencies[-1]:.10g}"
        loss = "—" if result.max_loss_db is None else f"{result.max_loss_db:.3f}"
        path = self.paths[row]
        set_row(self.grid, row, (
            path.name, frequency_range, str(len(frequencies)) if frequencies else "—",
            result.axes, loss, result.status, result.alignment.label if result.alignment else "—",
        ))
        self.grid.item(row, 6).setData(Qt.UserRole, result.assessment_details())
        self._color_assessment(row)
        self.grid.item(row, 0).setToolTip(display_workspace_path(path))
        message = result.detail
        if result.status == "Exported":
            message = display_workspace_path(Path(self.folder) / result.detail)
        elif result.status in ("Skipped", "Failed"):
            message = f"{message}. No output changed."
        self.grid.item(row, 5).setToolTip(f"{display_workspace_path(path)}\n{result.status}  {message}")
        self._selection_changed()

    def _color_assessment(self, row):
        item = self.grid.item(row, 6)
        tones = {"Aligned": "ready", "Review": "warning", "Misaligned": "error"}
        if hasattr(self.window(), "desk_state_color"):
            item.setForeground(self.window().desk_state_color(tones.get(item.text(), "")))

    def refresh_colors(self):
        for row in range(self.grid.rowCount()):
            self._color_assessment(row)

    def _start(self):
        self.worker = BatchWorker(
            self.paths, Path(self.folder), self.minimum.value(), self.maximum.value(), self.cache_dir, self,
        )
        for control in (self.settings, self.add, self.clear, self.remove, self.export):
            control.setEnabled(False)
        self.cancel.setEnabled(True)
        for row in range(len(self.paths)):
            self._show_result(row, ExportResult("Queued"))
        self.worker.started_file.connect(self._processing)
        self.worker.completed_file.connect(self._show_result)
        self.worker.finished.connect(self._finished)
        self.worker.start()

    def _processing(self, row):
        self._show_result(row, ExportResult("Processing"))
        self.status.setText(f"Processing file {row + 1} of {len(self.paths)}.")

    def stop(self):
        if self.worker:
            self.worker.requestInterruption()
            self.cancel.setEnabled(False)
            self.status.setText("Cancelling export…")

    def shutdown(self):
        if self.worker:
            self.stop()
            self.worker.wait()

    def _finished(self):
        self.worker.deleteLater()
        self.worker = None
        counts = Counter()
        for row in range(len(self.paths)):
            if self.grid.item(row, 5).text() == "Queued":
                self._show_result(row, ExportResult("Cancelled"))
            counts[self.grid.item(row, 5).text()] += 1
        reviews = sum(self.grid.item(row, 6).text() == Alignment.REVIEW.label
                      and self.grid.item(row, 5).text() == "Exported" for row in range(len(self.paths)))
        summary = ", ".join(f"{count} {key.lower()}" for key, count in counts.items())
        if reviews:
            summary += f". {reviews} exported for review"
        self.status.setText(summary + ". Select a row for details.")
        for control in (self.settings, self.add, self.clear, self.export, self.open_folder):
            control.setEnabled(True)
        self.cancel.setEnabled(False)
        self._selection_changed()
