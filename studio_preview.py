from __future__ import annotations

from pathlib import Path
from tempfile import TemporaryDirectory

import fitz
from PySide6.QtCore import QEvent, QProcess, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtSvgWidgets import QSvgWidget
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)


def _label(text: str = "", name: str = "helper") -> QLabel:
    label = QLabel(text)
    label.setObjectName(name)
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


class PdfReview(QWidget):
    def __init__(self, open_external):
        super().__init__()
        self.path: Path | None = None
        self._file_signature: tuple[int, int] | None = None
        self._document: fitz.Document | None = None
        self._layout_timer = QTimer(self)
        self._layout_timer.setSingleShot(True)
        self._layout_timer.setInterval(55)
        self._layout_timer.timeout.connect(self._render)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 12, 18, 12)
        title = QHBoxLayout()
        title.addWidget(_label("Review PDF", "deskTitle"), 1)
        external = QPushButton("Open externally")
        external.clicked.connect(open_external)
        title.addWidget(external)
        layout.addLayout(title)
        self.back = QPushButton("Back to output files")
        layout.addWidget(self.back, 0, Qt.AlignLeft)

        frame = QFrame(objectName="deskPanel")
        viewer = QVBoxLayout(frame)
        viewer.setContentsMargins(10, 10, 10, 10)
        toolbar = QHBoxLayout()
        self.filename = _label()
        self.freshness = _label()
        toolbar.addWidget(self.filename, 1)
        toolbar.addWidget(self.freshness)
        self.previous = QPushButton("‹", accessibleName="Previous PDF page")
        self.next = QPushButton("›", accessibleName="Next PDF page")
        self.page_number = _label()
        self.previous.clicked.connect(lambda: self.pages.setCurrentRow(self.pages.currentRow() - 1))
        self.next.clicked.connect(lambda: self.pages.setCurrentRow(self.pages.currentRow() + 1))
        toolbar.addWidget(self.previous)
        toolbar.addWidget(self.page_number)
        toolbar.addWidget(self.next)
        self.zoom = QComboBox(accessibleName="PDF zoom")
        self.zoom.addItem("Fit page", None)
        for value in (50, 75, 100, 125, 150, 200):
            self.zoom.addItem(f"{value}%", value)
        self.zoom.currentIndexChanged.connect(self._render)
        zoom_out = QPushButton("−", accessibleName="Zoom out")
        zoom_in = QPushButton("+", accessibleName="Zoom in")
        zoom_out.clicked.connect(lambda: self._step_zoom(-1))
        zoom_in.clicked.connect(lambda: self._step_zoom(1))
        toolbar.addWidget(zoom_out)
        toolbar.addWidget(self.zoom)
        toolbar.addWidget(zoom_in)
        viewer.addLayout(toolbar)

        content = QHBoxLayout()
        self.pages = QListWidget(accessibleName="PDF pages")
        self.pages.setFixedWidth(168)
        self.pages.setIconSize(QSize(62, 84))
        self.pages.setViewMode(QListView.IconMode)
        self.pages.setFlow(QListView.TopToBottom)
        self.pages.setWrapping(False)
        self.pages.setGridSize(QSize(146, 115))
        self.pages.setMovement(QListView.Static)
        self.pages.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.pages.currentRowChanged.connect(self._render)
        content.addWidget(self.pages)
        self.paper = _label("", "deskPaper")
        self.paper.setAlignment(Qt.AlignCenter)
        self.canvas = QScrollArea()
        self.canvas.setWidget(self.paper)
        self.canvas.setAlignment(Qt.AlignCenter)
        self.canvas.setObjectName("deskCanvas")
        self.canvas.viewport().installEventFilter(self)
        content.addWidget(self.canvas, 1)
        viewer.addLayout(content, 1)
        layout.addWidget(frame, 1)

    def _step_zoom(self, direction: int) -> None:
        index = self.zoom.currentIndex()
        if index == 0:
            index = self.zoom.findData(100)
        self.zoom.setCurrentIndex(max(0, min(self.zoom.count() - 1, index + direction)))

    def eventFilter(self, watched, event):
        if watched == self.canvas.viewport() and event.type() == QEvent.Resize:
            if self.zoom.currentData() is None:
                self._layout_timer.start()
        return super().eventFilter(watched, event)

    def set_freshness(self, stale: bool) -> None:
        self.freshness.setText("Out of date" if stale else "Up to date")

    def clear(self) -> None:
        if self._document is not None:
            self._document.close()
        self._document = None
        self.path = None
        self._file_signature = None
        self.pages.clear()
        self.paper.clear()

    def load(self, path: Path) -> None:
        if self.path == path:
            page_number = self.pages.currentRow()
        else:
            page_number = 0
        try:
            stat = path.stat()
            signature = (stat.st_mtime_ns, stat.st_size)
            if self.path == path and self._file_signature == signature:
                return
            self.clear()
            self.path = path
            self._file_signature = signature
            self.filename.setText(path.name)
            # Opening from memory avoids locking the PDF while a run publishes its replacement.
            self._document = fitz.open(stream=path.read_bytes(), filetype="pdf")
            if self._document.needs_pass or not self._document.page_count:
                raise ValueError("This PDF has no readable pages.")
            toc = {entry[2] - 1: entry[1] for entry in self._document.get_toc() if entry[2] > 0}
            page_labels = self._document.get_page_labels()
            for index, page in enumerate(self._document):
                label = page.get_label() if page_labels else ""
                title = toc.get(index) or self._page_heading(page) or f"Page {label or index + 1}"
                thumbnail = self._page_pixmap(page, min(62 / page.rect.width, 84 / page.rect.height))
                self.pages.addItem(QListWidgetItem(QIcon(thumbnail), title))
            self.pages.setCurrentRow(min(max(0, page_number), self.pages.count() - 1))
            self._layout_timer.start()
        except (OSError, RuntimeError, ValueError) as exc:
            self.clear()
            self.path = path
            self.filename.setText(path.name)
            self.paper.setText(f"Could not preview this PDF.\n{exc}")
            self.paper.resize(self.canvas.viewport().size())
            self._update_navigation(-1, 0)

    @staticmethod
    def _page_heading(page: fitz.Page) -> str:
        headings = {
            "technical specifications": "Specifications",
            "technical data": "Technical data",
            "vswr": "VSWR",
            "radiation pattern": "Radiation patterns",
            "radiation patterns": "Radiation patterns",
        }
        for line in page.get_text().splitlines():
            if line.strip().casefold() in headings:
                return headings[line.strip().casefold()]
        return ""

    @staticmethod
    def _page_pixmap(page: fitz.Page, scale: float) -> QPixmap:
        pixels = page.get_pixmap(matrix=fitz.Matrix(scale, scale), colorspace=fitz.csRGB, alpha=False)
        image = QImage(pixels.samples, pixels.width, pixels.height, pixels.stride, QImage.Format_RGB888)
        return QPixmap.fromImage(image)

    def _update_navigation(self, index: int, count: int) -> None:
        self.previous.setEnabled(index > 0)
        self.next.setEnabled(0 <= index < count - 1)
        self.page_number.setText(f"{index + 1} / {count}" if count else "")

    def _render(self) -> None:
        document = self._document
        index = self.pages.currentRow()
        count = document.page_count if document is not None else 0
        self._update_navigation(index, count)
        if not document or not 0 <= index < count:
            return
        page = document.load_page(index)
        zoom = self.zoom.currentData()
        available = self.canvas.viewport().size() - QSize(24, 24)
        ratio = max(0.1, min(available.width() / page.rect.width, available.height() / page.rect.height))
        if zoom is not None:
            ratio = zoom / 100
        dpr = self.devicePixelRatioF()
        pixmap = self._page_pixmap(page, ratio * dpr)
        pixmap.setDevicePixelRatio(dpr)
        self.paper.setPixmap(pixmap)
        self.paper.resize(pixmap.deviceIndependentSize().toSize())


class PlotStylePreview(QWidget):
    """Render a VSWR sample from the current input and settings using the normal plot CLI."""

    def __init__(self, command_for_output, existing_plot):
        super().__init__()
        self._command_for_output = command_for_output
        self._existing_plot = existing_plot
        self._temp = TemporaryDirectory(prefix="antenna-plot-preview-")
        self._file = Path(self._temp.name) / "preview-vswr.svg"
        self._running_key = None
        self._loaded_key = None
        self._stopping = False
        self._process = QProcess(self)
        self._process.finished.connect(self._finished)
        self._process.errorOccurred.connect(self._failed)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.choice = QComboBox(accessibleName="Plot to preview")
        self.choice.addItems(["VSWR", "Gain (last export)", "Radiation pattern (last export)"])
        self.choice.currentIndexChanged.connect(self.refresh)
        layout.addWidget(self.choice)
        self.graph = QSvgWidget()
        self.graph.setMinimumHeight(180)
        self.graph.setMaximumHeight(300)
        self.graph.setObjectName("deskPaper")
        self.graph.hide()
        layout.addWidget(self.graph)
        self.legend = QSvgWidget()
        self.legend.setFixedHeight(45)
        self.legend.setObjectName("deskPaper")
        self.legend.hide()
        layout.addWidget(self.legend)
        self.message = _label("Select a Touchstone file to preview VSWR.")
        layout.addWidget(self.message)
        layout.addStretch(1)

    def _render_request(self):
        args = self._command_for_output(self._file)
        if not args:
            return None
        # The normal VSWR command puts the Touchstone path after the Python and script arguments.
        try:
            stat = Path(args[3]).stat()
        except OSError:
            return None
        return (args, stat.st_mtime_ns, stat.st_size)

    def refresh(self) -> None:
        if self._stopping:
            return
        if self.choice.currentIndex():
            path = self._existing_plot(self.choice.currentIndex())
            self._load_svg(path, "Generate this plot to preview it here.")
            return
        request = self._render_request()
        if not request:
            self._load_svg(None, "Select a valid Touchstone file to preview VSWR.")
            return
        if self._process.state() != QProcess.NotRunning:
            return
        if request == self._loaded_key:
            self._load_svg(self._file, "Could not preview VSWR. Check the Touchstone file and frequency range.")
            return
        self._running_key = request
        self._load_svg(None, "Rendering VSWR preview…")
        args = request[0]
        self._process.start(args[0], args[1:])

    def _load_svg(self, path: Path | None, empty_message: str) -> None:
        self.legend.hide()
        if path is not None and path.is_file():
            self.graph.load(str(path))
            if self.graph.renderer().isValid():
                self.graph.renderer().setAspectRatioMode(Qt.KeepAspectRatio)
                self.graph.show()
                legend = path.with_name(f"{path.stem}-legend.svg")
                if legend.is_file():
                    self.legend.load(str(legend))
                    if self.legend.renderer().isValid():
                        self.legend.renderer().setAspectRatioMode(Qt.KeepAspectRatio)
                        self.legend.show()
                self.message.setText("Export appearance" if self.choice.currentIndex() == 0 else "Last exported plot")
                return
        self.graph.hide()
        self.message.setText(empty_message)

    def _finished(self, exit_code, _status) -> None:
        self._loaded_key = self._running_key
        self._running_key = None
        if exit_code != 0:
            self._file.unlink(missing_ok=True)
        if self._stopping or not self.isVisible():
            return
        self.refresh()

    def _failed(self, error) -> None:
        if self._running_key is not None and error == QProcess.ProcessError.FailedToStart:
            self._finished(-1, QProcess.CrashExit)

    def stop(self) -> None:
        self._stopping = True
        if self._process.state() != QProcess.NotRunning:
            self._process.kill()
            self._process.waitForFinished(1000)
        self._temp.cleanup()
