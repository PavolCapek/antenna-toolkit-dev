from __future__ import annotations

from pathlib import Path

import fitz
from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QFrame, QHBoxLayout, QLabel, QListView, QListWidget, QListWidgetItem,
    QPushButton, QScrollArea, QVBoxLayout, QWidget,
)

from studio_help import InfoButton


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
        title.addWidget(InfoButton(
            "Review PDF", "Select a thumbnail or use the arrow buttons to change pages. Choose Fit page to see the whole page.",
        ))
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
