from __future__ import annotations

from enum import IntEnum
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QBoxLayout, QButtonGroup, QFrame, QHeaderView, QHBoxLayout, QLabel,
    QListWidget, QListWidgetItem, QMenu, QPushButton, QScrollArea, QStackedWidget, QStyle, QTableWidget,
    QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from studio_help import InfoButton
from studio_preview import PdfReview
from studio_run import DATASHEET_STAGES
from studio_runtime import STAGE_DEFINITIONS
from studio_support import display_workspace_path, open_in_file_manager


BUILD_LABELS = {
    "beam": "Far-field workbook",
    "compliance": "Standards compliance",
    "extract": "Extract data",
    "plot": "Radiation plots",
    "vswr": "VSWR plot",
    "datasheet": "Datasheet PDF",
    "adf": "NSMA ADF envelope",
}


class DeskPage(IntEnum):
    PROJECT_SOURCES = 0
    PROJECT_DOCUMENT = 1
    PRESETS = 2
    GENERATE = 3
    OUTPUTS = 4
    NETSIM = 5


PROJECT_NAV_ICON_STROKES = {
    DeskPage.PROJECT_SOURCES: (
        ((1.5, 13), (1.5, 4), (5.5, 4), (7.5, 6), (14.5, 6), (14.5, 13), (1.5, 13)),
        ((8, 7.5), (8, 11)),
        ((6, 9.5), (8, 11.5), (10, 9.5)),
    ),
    DeskPage.PROJECT_DOCUMENT: (
        ((3.5, 14.5), (3.5, 1.5), (9, 1.5), (12.5, 5), (12.5, 14.5), (3.5, 14.5)),
        ((9, 1.5), (9, 5), (12.5, 5)),
        ((6, 8), (10, 8)),
        ((6, 11), (10, 11)),
    ),
    DeskPage.PRESETS: (
        ((1.5, 4), (14.5, 4)), ((5, 2.5), (5, 5.5)),
        ((1.5, 8), (14.5, 8)), ((10.5, 6.5), (10.5, 9.5)),
        ((1.5, 12), (14.5, 12)), ((7, 10.5), (7, 13.5)),
    ),
}


def project_nav_icon(page: DeskPage, color: QColor) -> QIcon:
    pixmap = QPixmap(32, 32)
    pixmap.setDevicePixelRatio(2)
    pixmap.fill(Qt.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.setPen(QPen(color, 1.35, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
    path = QPainterPath()
    for first, *points in PROJECT_NAV_ICON_STROKES[page]:
        path.moveTo(*first)
        for point in points:
            path.lineTo(*point)
    painter.drawPath(path)
    painter.end()
    return QIcon(pixmap)


def datasheet_template_label(filename: str) -> str:
    stem = Path(filename).stem.replace("_", " ").replace("-", " ")
    return " ".join(stem.split()) or filename or "Template"


def heading(text: str, *, page: bool = False) -> QLabel:
    label = QLabel(text)
    label.setObjectName("deskTitle" if page else "deskSection")
    label.setTextFormat(Qt.PlainText)
    return label


def detail(text: str = "") -> QLabel:
    label = QLabel(text)
    label.setObjectName("helper")
    label.setTextFormat(Qt.PlainText)
    label.setWordWrap(True)
    return label


def panel(title: str = "", *, help_text: str = "") -> tuple[QFrame, QVBoxLayout]:
    frame = QFrame()
    frame.setObjectName("deskPanel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(16, 14, 16, 14)
    layout.setSpacing(10)
    if help_text:
        header = QHBoxLayout()
        header.addWidget(heading(title), 1)
        header.addWidget(InfoButton(title, help_text))
        layout.addLayout(header)
    elif title:
        layout.addWidget(heading(title))
    return frame, layout


def menu_button(title: str) -> tuple[QToolButton, QMenu]:
    button = QToolButton(text=title, popupMode=QToolButton.InstantPopup)
    menu = QMenu(button)
    button.setMenu(menu)
    return button, menu


def table(headers: tuple[str, ...], stretch: int, grid: QTableWidget | None = None) -> QTableWidget:
    if grid is None:
        grid = QTableWidget()
    grid.setColumnCount(len(headers))
    grid.setHorizontalHeaderLabels(headers)
    grid.horizontalHeader().setDefaultAlignment(Qt.AlignLeft | Qt.AlignVCenter)
    grid.verticalHeader().hide()
    grid.verticalHeader().setDefaultSectionSize(38)
    grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
    grid.horizontalHeader().setSectionResizeMode(stretch, QHeaderView.Stretch)
    grid.setSelectionBehavior(QAbstractItemView.SelectRows)
    grid.setEditTriggers(QAbstractItemView.NoEditTriggers)
    grid.setShowGrid(False)
    grid.setAlternatingRowColors(True)
    grid.setWordWrap(False)
    return grid


def set_row(grid: QTableWidget, row: int, cells: tuple[str, ...]) -> None:
    for column, value in enumerate(cells):
        item = grid.item(row, column)
        if item is None:
            item = QTableWidgetItem()
            grid.setItem(row, column, item)
        if item.text() != value:
            item.setText(value)
            item.setToolTip(value)


class FrequencyList(QListWidget):
    transfer = Signal(float)

    def __init__(self, label: str):
        super().__init__(accessibleName=label)
        self.setMinimumHeight(140)
        self._frequencies: tuple[tuple[float, bool], ...] = ()
        self.itemClicked.connect(self._transfer_item)

    def show_frequencies(self, frequencies: tuple[tuple[float, bool], ...]) -> None:
        if frequencies == self._frequencies:
            return
        self._frequencies = frequencies
        current_row = self.currentRow()
        scroll = self.verticalScrollBar().value()
        self.clear()
        for value, available in frequencies:
            text = f"{value:.6f}".rstrip("0").rstrip(".") + " GHz"
            item = QListWidgetItem(text if available else f"{text} (unavailable)")
            item.setData(Qt.UserRole, value)
            self.addItem(item)
        if current_row >= 0 and self.count():
            self.setCurrentRow(min(current_row, self.count() - 1))
        self.verticalScrollBar().setValue(scroll)

    def _transfer_item(self, item: QListWidgetItem) -> None:
        self.transfer.emit(item.data(Qt.UserRole))

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Space) and self.currentItem() is not None:
            if not event.isAutoRepeat():
                self._transfer_item(self.currentItem())
            event.accept()
            return
        super().keyPressEvent(event)


class SourceTable(QTableWidget):
    def __init__(self, add_files):
        super().__init__()
        self.add_files = add_files
        self.setAcceptDrops(True)
        self.setDragDropMode(QAbstractItemView.DropOnly)

    @staticmethod
    def _dropped_files(event) -> list[str]:
        return [
            url.toLocalFile() for url in event.mimeData().urls()
            if url.isLocalFile() and url.toLocalFile().lower().endswith(".ffs")
        ]

    def dragEnterEvent(self, event) -> None:
        if self._dropped_files(event):
            event.acceptProposedAction()

    def dragMoveEvent(self, event) -> None:
        if self._dropped_files(event):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        files = self._dropped_files(event)
        if files:
            self.add_files(files)
            event.acceptProposedAction()


class BuildColumns(QWidget):
    def __init__(self, build: QWidget, readiness: QWidget):
        super().__init__()
        layout = QBoxLayout(QBoxLayout.LeftToRight, self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        layout.addWidget(build, 3)
        layout.addWidget(readiness, 2)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        direction = QBoxLayout.TopToBottom if self.width() < 850 else QBoxLayout.LeftToRight
        self.layout().setDirection(direction)


class GenerationDeskMixin:
    def desk_state_color(self, state: str) -> QColor:
        dark = self.palette().window().color().lightness() < 128
        colors = {
            "ready": ("#8bd491", "#255e31"),
            "warning": ("#ffcd76", "#885000"),
            "error": ("#ff8992", "#a9212d"),
            "active": ("#ffac69", "#883f10"),
        }
        selected = colors.get(state)
        return QColor(selected[0 if dark else 1]) if selected else self.palette().text().color()

    def desk_state_label(self, label: QLabel, state: str) -> None:
        color = self.desk_state_color(state).name()
        style = f"color: {color};"
        if label.styleSheet() != style:
            label.setStyleSheet(style)

    def build_desk_shell(
        self, root: QVBoxLayout, sources_page: QWidget, document_page: QWidget,
        generate_page: QWidget, output_page: QWidget,
    ) -> None:
        self._desk_run_project = ""
        self._desk_run_plan: dict[str, str] = {}
        self._desk_manual_steps: list[str] = []
        self._desk_completed_steps: set[str] = set()
        self._desk_start_error = ""
        self._desk_sources_signature = None
        self._desk_output_files: list[Path] = []
        self._desk_output_signature = None
        self._desk_pdf_stale = False

        shell = QHBoxLayout()
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        root.addLayout(shell, 1)
        rail = QFrame()
        rail.setObjectName("deskRail")
        rail.setFixedWidth(218)
        self.desk_rail = rail
        navigation = QVBoxLayout(rail)
        navigation.setContentsMargins(13, 14, 13, 12)
        navigation.setSpacing(7)
        project_label = detail("Active project")
        project_label.setBuddy(self.project_combo)
        self.project_combo.setAccessibleName("Active project")
        project_selector_header = QHBoxLayout()
        project_selector_header.addWidget(project_label, 1)
        project_selector_header.addWidget(InfoButton(
            "Active project", "Choose a saved project to work on. Use New Project to add one, or Project actions to manage saved projects.",
        ))
        navigation.addLayout(project_selector_header)
        navigation.addWidget(self.project_combo)
        self.desk_new_project = QPushButton("New Project")
        self.desk_new_project.setObjectName("primaryButton")
        self.desk_new_project.clicked.connect(self.create_project)
        navigation.addWidget(self.desk_new_project)
        navigation.addWidget(self.project_more_button, 0, Qt.AlignLeft)
        navigation.addSpacing(12)
        shell.addWidget(rail)

        workspace = QWidget()
        workspace_layout = QVBoxLayout(workspace)
        workspace_layout.setContentsMargins(0, 0, 0, 0)
        workspace_layout.setSpacing(0)
        shell.addWidget(workspace, 1)
        self.desk_project_header = QWidget()
        setup_header = QHBoxLayout(self.desk_project_header)
        setup_header.setContentsMargins(18, 12, 18, 0)
        title_block = QVBoxLayout()
        self.desk_project_heading = heading("Project Sources", page=True)
        title_block.addWidget(self.desk_project_heading)
        title_block.addWidget(self.project_name)
        setup_header.addLayout(title_block, 1)
        self.desk_apply_preset = QPushButton("Use preset…")
        self.desk_apply_preset.clicked.connect(self._choose_and_apply_preset)
        setup_header.addWidget(InfoButton(
            "Project settings", "Use preset previews and links shared settings. Save project keeps the selected inputs and document settings.",
        ))
        setup_header.addWidget(self.desk_apply_preset)
        setup_header.addWidget(self.project_save_button)
        workspace_layout.addWidget(self.desk_project_header)
        self.desk_pages = QStackedWidget()
        workspace_layout.addWidget(self.desk_pages, 1)

        self.desk_outputs = QStackedWidget()
        self.desk_outputs.addWidget(output_page)
        self.desk_pdf = PdfReview(self._open_pdf_externally)
        self.desk_pdf.back.clicked.connect(self._show_desk_outputs)
        self.desk_outputs.addWidget(self.desk_pdf)
        presets = QWidget()
        presets_layout = QVBoxLayout(presets)
        presets_layout.setContentsMargins(18, 12, 18, 10)
        presets_layout.addWidget(heading("Presets", page=True))
        presets_layout.addWidget(self.preset_section, 1)
        netsim_scroll = QScrollArea()
        netsim_scroll.setWidgetResizable(True)
        netsim_scroll.setWidget(self.netsim_page)
        for page in (sources_page, document_page, presets, generate_page, self.desk_outputs, netsim_scroll):
            self.desk_pages.addWidget(page)

        self.desk_nav = QButtonGroup(self)
        for page, name, icon in (
            (DeskPage.PROJECT_SOURCES, "Project Sources", None),
            (DeskPage.PROJECT_DOCUMENT, "Project Document", None),
            (DeskPage.PRESETS, "Presets", None),
            (DeskPage.GENERATE, "Generate", QStyle.SP_MediaPlay),
            (DeskPage.OUTPUTS, "Output files", QStyle.SP_FileIcon),
            (DeskPage.NETSIM, "NetSim Export", QStyle.SP_DialogSaveButton),
        ):
            button = QPushButton(name)
            button.setObjectName("deskNav")
            button.setCheckable(True)
            navigation.addWidget(button)
            self.desk_nav.addButton(button, page)
            if icon is not None:
                button.setProperty("standardIcon", int(icon))
        self.desk_nav.button(DeskPage.PROJECT_SOURCES).setChecked(True)
        self.desk_nav.idClicked.connect(self._show_desk_page)
        navigation.addStretch(1)
        navigation.addWidget(self.console_toggle)
        navigation.addWidget(self.help_button)
        navigation.addWidget(self.theme_selector)
        self.desk_status = detail()
        self.statusBar().addWidget(self.desk_status, 1)
        self.statusBar().addPermanentWidget(self.project_save_state_indicator)
        self.statusBar().messageChanged.connect(lambda message: self.desk_status.setVisible(not message))
        self.desk_pages.currentChanged.connect(self._sync_desk_navigation)

    def refresh_desk_icons(self) -> None:
        color = self.palette().text().color()
        for button in self.desk_nav.buttons():
            page = DeskPage(self.desk_nav.id(button))
            if page in PROJECT_NAV_ICON_STROKES:
                button.setIcon(project_nav_icon(page, color))
                continue
            native = self.style().standardIcon(QStyle.StandardPixmap(button.property("standardIcon")))
            pixmap = native.pixmap(16, 16)
            if not pixmap.isNull():
                painter = QPainter(pixmap)
                painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
                painter.fillRect(pixmap.rect(), color)
                painter.end()
                button.setIcon(QIcon(pixmap))

    def _show_desk_page(self, index: int) -> None:
        if index == DeskPage.OUTPUTS:
            self._show_desk_outputs()
        elif index == DeskPage.PRESETS:
            self._select_assigned_preset()
        self.desk_pages.setCurrentIndex(index)
        if index != DeskPage.NETSIM:
            self.refresh_derived_paths()

    def _sync_desk_navigation(self, index: int) -> None:
        button = self.desk_nav.button(index)
        button.setChecked(True)
        project_page = index in (DeskPage.PROJECT_SOURCES, DeskPage.PROJECT_DOCUMENT)
        self.desk_project_header.setVisible(project_page)
        if project_page:
            self.desk_project_heading.setText(button.text())
            self.store.set("desk_setup_tab_name", "Sources" if index == DeskPage.PROJECT_SOURCES else "Document")
            self.store.set("desk_setup_section", "Project")
        elif index == DeskPage.PRESETS:
            self.store.set("desk_setup_section", "Presets")
        # Project readiness and save state do not apply to the standalone exporter.
        self.statusBar().setVisible(index != DeskPage.NETSIM)
        self.project_save_state_indicator.setVisible(index != DeskPage.PRESETS)

    def _focus_desk_issue(self, code: str) -> None:
        if code == "missing_project":
            self.create_project()
        elif code == "missing_preset":
            self._show_inputs_tab()
            self._choose_and_apply_preset()
        elif code == "missing_template":
            if self._show_project_preset("PDF settings"):
                self.preset_editor.datasheet_template_combo.setFocus()
        elif code.startswith(("invalid_frequency", "invalid_compliance", "missing_compliance")):
            if self._show_project_preset("Processing"):
                editor = self.preset_editor
                field = {
                    "invalid_frequency_window": editor.shared_fmin,
                    "invalid_compliance_sector_width": editor.compliance_sector_width,
                    "missing_compliance_sector_center": editor.compliance_sector_center,
                }.get(code, editor.compliance_fmin)
                field.setFocus()
        else:
            self._show_inputs_tab()
            if code == "google_sheet_auth_required":
                self.technical_data_mode.setCurrentIndex(1)
                focus = self.google_credentials_button
            elif code.startswith(("missing_technical", "invalid_technical", "google_sheet")):
                google = self.technical_data_is_google_sheet()
                if self.selected_technical_data():
                    self.technical_data_mode.setCurrentIndex(int(google))
                focus = (
                    self.google_sheet_technical_data_button
                    if self.technical_data_mode.currentIndex() else self.select_technical_data_button
                )
            elif "touchstone" in code:
                focus = self.select_s2p_button
            else:
                focus = self.add_ffs_button
            focus.setFocus()

    def build_desk_sources(self, add_files) -> QTableWidget:
        self.desk_sources = table(("Enabled", "File", "Port", "Status"), 1, SourceTable(add_files))
        self.desk_sources.setAccessibleName("Far-field files")
        self.desk_sources.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.desk_sources.setMinimumHeight(155)
        self.desk_sources.setMaximumHeight(275)
        self.desk_sources.itemChanged.connect(self._desk_source_checked)
        self.desk_sources.itemSelectionChanged.connect(self._desk_source_selected)
        return self.desk_sources

    def _desk_source_checked(self, item: QTableWidgetItem) -> None:
        if item.column() != 0 or item.row() >= self.ffs_list.count():
            return
        self.ffs_list.item(item.row()).setCheckState(item.checkState())

    def _desk_source_selected(self) -> None:
        rows = {index.row() for index in self.desk_sources.selectionModel().selectedRows()}
        for index in range(self.ffs_list.count()):
            self.ffs_list.item(index).setSelected(index in rows)

    def _refresh_desk_sources(self, issues: list) -> None:
        files = self.collect_ffs_items()
        rows = [
            (str(item["path"]), bool(item["enabled"]), str(item["port_label"]), self._cached_path_exists(Path(str(item["path"]))))
            for item in files
        ]
        touchstone = self.selected_s2p()
        touchstone_ready = bool(touchstone and self._cached_path_exists(Path(touchstone)))
        signature = rows
        grid = self.desk_sources
        with QSignalBlocker(grid):
            if signature != self._desk_sources_signature:
                self._desk_sources_signature = signature
                grid.setRowCount(len(rows))
                for index, (path, enabled, port, exists) in enumerate(rows):
                    state = ("Ready" if exists else "File missing") if enabled else "Disabled"
                    set_row(grid, index, ("", Path(path).name, port or "—", state))
                    grid.item(index, 1).setToolTip(display_workspace_path(path))
                    checkbox = grid.item(index, 0)
                    checkbox.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
                    checkbox.setCheckState(Qt.Checked if enabled else Qt.Unchecked)
                    grid.item(index, 3).setForeground(self.desk_state_color("ready" if exists and enabled else "warning" if enabled else ""))
                grid.setFixedHeight(min(270, max(118, 39 * (len(rows) + 2))))
            selected = {
                index for index in range(self.ffs_list.count()) if self.ffs_list.item(index).isSelected()
            }
            selection = grid.selectionModel()
            for index in range(self.ffs_list.count()):
                command = QItemSelectionModel.Select if index in selected else QItemSelectionModel.Deselect
                selection.select(grid.model().index(index, 0), command | QItemSelectionModel.Rows)
        by_source = (
            ("Far-field", ("missing_ffs",)),
            ("Touchstone", ("missing_touchstone", "invalid_touchstone")),
            ("Technical data", ("missing_technical", "invalid_technical", "google_sheet")),
            ("Template", ("missing_template",)),
        )
        self.desk_touchstone_state.setText(
            "Ready" if touchstone_ready else "File missing" if touchstone else "Select a Touchstone file."
        )
        self.desk_state_label(self.desk_touchstone_state, "ready" if touchstone_ready else "warning")
        for label, (title, prefixes) in zip(self.desk_source_checks, by_source):
            issue = next((item for item in issues if item.code.startswith(prefixes)), None)
            optional_missing = title == "Technical data" and not self.selected_technical_data()
            label.setText(issue.message if issue else "Technical data omitted" if optional_missing else f"{title} ready")
            label.setVisible(bool(self.active_project_slug))
            self.desk_state_label(label, "warning" if issue else "" if optional_missing else "ready")
        technical_issue = next(
            (issue for issue in issues if issue.code.startswith(by_source[2][1])), None
        )
        self.desk_technical_issue.setText(technical_issue.message if technical_issue else "")
        self.desk_technical_issue.setVisible(technical_issue is not None)

    def build_desk_generate(self, layout: QVBoxLayout) -> None:
        layout.addWidget(heading("Generate datasheet", page=True))
        header = QHBoxLayout()
        self.desk_generate_project = detail()
        header.addWidget(self.desk_generate_project, 1)
        header.addWidget(InfoButton(
            "Run actions", "Validate project checks inputs and settings before a run. Run actions lets you build everything, run one stage, or retry failed or stale outputs.",
        ))
        self.project_validate_action = QAction("Validate project", self)
        self.project_validate_action.triggered.connect(self.validate_project)
        self.desk_validate_project = QToolButton()
        self.desk_validate_project.setDefaultAction(self.project_validate_action)
        header.addWidget(self.desk_validate_project)
        self.desk_run_actions, run_menu = menu_button("Run actions")
        run_menu.setToolTipsVisible(True)
        self.project_run_full_action = run_menu.addAction("Run Full Pipeline", self.run_full)
        self.project_run_needed_action = run_menu.addAction("Run failed/stale only", self.run_needed_outputs)
        self.project_run_menu = run_menu.addMenu("Run stage")
        self.project_run_beam_action = self.project_run_menu.addAction("Workbook only", self.run_beam)
        self.project_run_compliance_action = self.project_run_menu.addAction("Compliance only", self.run_compliance)
        self.project_run_extract_action = self.project_run_menu.addAction("Extract data", self.run_extract)
        self.project_run_plot_action = self.project_run_menu.addAction("Plots only", self.run_plot)
        self.project_run_vswr_action = self.project_run_menu.addAction("VSWR only", self.run_vswr)
        self.project_run_datasheet_action = self.project_run_menu.addAction("Datasheet only", self.run_datasheet)
        self.project_run_adf_action = self.project_run_menu.addAction("ADF envelope only", self.run_adf)
        header.addWidget(self.desk_run_actions)
        layout.addLayout(header)
        banner, banner_layout = panel()
        self.desk_banner = banner
        banner_row = QHBoxLayout()
        banner_info = QVBoxLayout()
        self.desk_headline = heading("Select a project")
        self.desk_run_detail = detail()
        banner_info.addWidget(self.desk_headline)
        banner_info.addWidget(self.desk_run_detail)
        banner_row.addLayout(banner_info, 1)
        self.desk_run_action = QPushButton("New project")
        self.desk_run_action.setObjectName("primaryButton")
        self.desk_run_action.clicked.connect(self._desk_run_action)
        banner_row.addWidget(self.desk_run_action)
        banner_row.addWidget(self.btn_cancel)
        banner_layout.addLayout(banner_row)
        banner_layout.addWidget(self.busy)
        layout.addWidget(banner)

        steps, steps_layout = panel(
            "Build steps", help_text="See which steps will run and which files can be reused. If a step fails, open Show Console for details.",
        )
        self.desk_build_grid = table(("Step", "Status", "Details"), 2)
        self.desk_build_grid.setAccessibleName("Datasheet build steps")
        self.desk_build_grid.setSelectionMode(QAbstractItemView.NoSelection)
        self.desk_build_grid.setRowCount(len(DATASHEET_STAGES))
        self.desk_build_grid.setMinimumHeight(42 + 38 * len(DATASHEET_STAGES))
        steps_layout.addWidget(self.desk_build_grid)
        self.desk_readiness, readiness_layout = panel(
            "Readiness", help_text="Check that the inputs and PDF template are available, and see which preset the project uses.",
        )
        self.desk_source_checks = [detail() for _ in range(4)]
        for label in self.desk_source_checks:
            readiness_layout.addWidget(label)
        self.desk_active_preset = detail()
        readiness_layout.addWidget(heading("Assigned preset"))
        readiness_layout.addWidget(self.desk_active_preset)
        readiness_layout.addStretch(1)
        layout.addWidget(BuildColumns(steps, self.desk_readiness))

        self.desk_regenerate = QPushButton("Regenerate PDF")
        self.desk_regenerate.clicked.connect(lambda: self.run_desk_datasheet(force_pdf=True))
        layout.addWidget(self.desk_regenerate, 0, Qt.AlignRight)

    def _refresh_desk_generate(self, plan: dict[str, str], issues: list, active: bool) -> None:
        has_project = bool(self.active_project_slug)
        same_project = has_project and self._desk_run_project == self.active_project_slug
        pdf_job = bool(same_project and self._desk_run_plan)
        manual_steps = self._desk_manual_steps if same_project else []
        run_steps = self._desk_run_plan if pdf_job else manual_steps
        self.desk_generate_project.setText(
            f"{self.active_project_name}  ·  {datasheet_template_label(self.selected_datasheet_template_name())}"
            if has_project else ""
        )
        failed = next(
            (key for key in reversed(DATASHEET_STAGES) if key in plan and self._stage_state(key).get("status") == "failed"),
            "",
        )
        error = self._desk_start_error if pdf_job else ""
        self._desk_issue_code = issues[0].code if issues else ""
        if active:
            if list(run_steps) == ["adf"]:
                title = "Building ADF envelope"
            else:
                title = "Generating PDF" if pdf_job else "Run in progress"
            message = self.run_info.text() if self._preparing_desk_run else self._running_summary_text()
            action, tone = "", "running"
        elif issues:
            title = "Setup needs attention" if has_project else "Select a project"
            message = "\n".join(issue.message for issue in issues)
            action, tone = ("Fix input" if has_project else "New project"), "warning"
        elif error or failed:
            title = f"{BUILD_LABELS[failed]} failed" if failed else "Could not start generation"
            message = error or "Use Show Console to inspect the error. Completed steps can be reused."
            action, tone = "Retry failed step", "error"
        elif not plan:
            title, message = "Datasheet ready", "The PDF matches the current project inputs and settings."
            action, tone = "Review PDF", "ready"
        elif list(plan) == ["adf"]:
            title, message = "ADF envelope needs an update", plan["adf"]
            action, tone = "Build ADF envelope", "running"
        else:
            title, message = "Ready to generate", f"{len(plan)} of {len(DATASHEET_STAGES)} steps will run."
            action, tone = "Generate PDF", "running"
        self.desk_headline.setText(title)
        self.desk_run_detail.setText(message)
        if self.desk_banner.property("tone") != tone:
            self.desk_banner.setProperty("tone", tone)
            self.desk_banner.style().unpolish(self.desk_banner)
            self.desk_banner.style().polish(self.desk_banner)
        self.desk_run_action.setText(action)
        self.desk_run_action.setVisible(bool(action))
        self.desk_regenerate.setVisible(not active and not issues and not plan and not error)
        self.desk_status.setText(f"{title}  ·  {self.active_project_name}" if has_project else title)
        steps = list(DATASHEET_STAGES)
        if "compliance" in manual_steps:
            steps.insert(1, "compliance")
        self.desk_build_grid.setRowCount(len(steps))
        self.desk_build_grid.setMinimumHeight(42 + 38 * len(steps))
        adf_range_valid = self._adf_frequency_window_valid(self.current_preset_settings())
        for row, key in enumerate(steps):
            state = self._stage_state(key) if has_project else {}
            status = state.get("status")
            is_run_step = key in run_steps
            finished = is_run_step and key in self._desk_completed_steps
            if key == self._current_stage_key:
                cells = "Running", self._live_stage_progress_text(key) or "Working…"
            elif key in self._pending_stage_keys or (active and is_run_step and not finished):
                cells = "Waiting", "Queued for this run"
            elif finished and status == "success" and (active or key not in plan):
                cells = "Done", "Output saved"
            elif status == "failed" and (key in plan or is_run_step):
                cells = "Failed", "Use Show Console"
            elif key in manual_steps and status == "cancelled":
                cells = "Cancelled", "The run was cancelled"
            elif key in manual_steps and status == "blocked":
                cells = "Blocked", "The previous build stopped"
            elif status in {"blocked", "cancelled"} and key in plan and bool(failed or active):
                cells = "Waiting", "The previous build stopped"
            elif key in plan:
                cells = ("Generate" if key == "datasheet" else "Rebuild"), plan[key]
            elif key == "adf" and not adf_range_valid:
                cells = "Setup needed", "Fix the compliance frequency range in Presets"
            elif has_project:
                reused = pdf_job and (active or not plan)
                cells = ("Reused" if reused else "Reuse"), "Output is up to date"
            else:
                cells = "Waiting", "Complete project setup"
            set_row(self.desk_build_grid, row, (BUILD_LABELS[key], *cells))
            tone_by_status = {
                "Done": "ready", "Failed": "error", "Running": "active",
                "Rebuild": "warning", "Generate": "active",
            }
            self.desk_build_grid.item(row, 1).setForeground(self.desk_state_color(tone_by_status.get(cells[0], "")))

    def _desk_run_action(self) -> None:
        if self._desk_issue_code:
            self._focus_desk_issue(self._desk_issue_code)
        elif self.desk_run_action.text() == "Review PDF":
            self.review_desk_pdf()
        else:
            self.run_desk_datasheet(force_pdf=bool(self._desk_start_error))

    def build_desk_outputs(self, layout: QVBoxLayout) -> None:
        title = QVBoxLayout()
        title.addWidget(heading("Output files", page=True))
        self.desk_output_location = detail()
        title.addWidget(self.desk_output_location)
        layout.addLayout(title)
        pdf, pdf_layout = panel(
            "Datasheet PDF", help_text="Review the last PDF in Studio or open it in your default PDF viewer.",
        )
        pdf_row = QHBoxLayout()
        info = QVBoxLayout()
        self.desk_output_pdf = heading("No PDF generated")
        self.desk_output_pdf.setWordWrap(True)
        self.desk_output_pdf_status = detail()
        info.addWidget(self.desk_output_pdf)
        info.addWidget(self.desk_output_pdf_status)
        pdf_row.addLayout(info, 1)
        self.desk_external_pdf = QPushButton("Open externally")
        self.desk_external_pdf.clicked.connect(self._open_pdf_externally)
        pdf_row.addWidget(self.desk_external_pdf)
        self.desk_review_button = QPushButton("Review PDF")
        self.desk_review_button.setObjectName("primaryButton")
        self.desk_review_button.clicked.connect(self.review_desk_pdf)
        pdf_row.addWidget(self.desk_review_button)
        pdf_layout.addLayout(pdf_row)
        layout.addWidget(pdf)
        self.desk_other_files, other_layout = panel(
            "Other generated files",
            help_text="Select a file to open it. Clear generated files removes exports for one stage or for the whole project and keeps your inputs and settings.",
        )
        self.desk_file_grid = table(("Output", "File", "Status"), 1)
        self.desk_file_grid.setAccessibleName("Generated project files")
        self.desk_file_grid.setMinimumHeight(120)
        self.desk_file_grid.setSelectionMode(QAbstractItemView.SingleSelection)
        self.desk_file_grid.cellDoubleClicked.connect(lambda row, _column: self._open_output_row(row))
        self.desk_file_grid.itemSelectionChanged.connect(self._refresh_output_open_button)
        file_actions = QHBoxLayout()
        self.desk_open_folder = QPushButton("Open output folder")
        self.desk_open_folder.clicked.connect(self._open_desk_folder)
        file_actions.addWidget(self.desk_open_folder)
        self.desk_clear_outputs, clear_menu = menu_button("Clear generated files")
        self.project_delete_outputs_action = clear_menu.addAction("Clear all generated files…", self.delete_all_outputs)
        stage_cleanup = clear_menu.addMenu("Clear stage outputs")
        self.project_stage_cleanup_actions = {
            key: stage_cleanup.addAction(label, lambda key=key: self.delete_stage_output(key))
            for key, label in STAGE_DEFINITIONS
        }
        file_actions.addWidget(self.desk_clear_outputs)
        file_actions.addStretch(1)
        self.desk_open_selected = QPushButton("Open selected file")
        self.desk_open_selected.clicked.connect(lambda: self._open_output_row(self.desk_file_grid.currentRow()))
        file_actions.addWidget(self.desk_open_selected)
        other_layout.addLayout(file_actions)
        other_layout.addWidget(self.desk_file_grid, 1)
        layout.addWidget(self.desk_other_files, 1)

    def _refresh_desk_outputs(self, pdf_stale: bool) -> None:
        project = bool(self.active_project_slug)
        path = self.deduced_datasheet_output() if project else None
        exists = bool(path and self._cached_path_exists(path))
        location = display_workspace_path(self.project_results_dir()) if project else ""
        name = path.name if path else "No project selected"
        status = ("Out of date" if pdf_stale else "Up to date") if exists else "No PDF generated"
        self._desk_pdf_stale = pdf_stale
        self.desk_output_pdf.setText(name)
        self.desk_output_pdf_status.setText(status)
        tone = ("warning" if pdf_stale else "ready") if exists else ""
        self.desk_state_label(self.desk_output_pdf_status, tone)
        self.desk_output_location.setText(location)
        for widget in (self.desk_review_button, self.desk_external_pdf):
            widget.setEnabled(exists)
        self.desk_open_folder.setEnabled(project)
        self.desk_pdf.set_freshness(pdf_stale)
        if self.desk_outputs.currentIndex() == 1 and (not exists or self.desk_pdf.path != path):
            self._show_desk_outputs()
        if self.desk_outputs.currentIndex() == 1 and exists:
            self.desk_pdf.load(path)

        rendered: list[tuple[str, Path, str]] = []
        if project:
            for key, title in (
                ("beam", "Far-field workbook"), ("adf", "NSMA ADF envelope"), ("extract", "Extract workbook"),
                ("plot", "Plot"), ("vswr", "VSWR plot"), ("compliance", "Standards compliance"),
            ):
                paths = self._stage_output_files(key)
                if key == "beam":
                    paths = paths[:1]
                elif key == "plot":
                    paths = [asset for asset in paths if asset.suffix.lower() == ".svg" and asset.parent == self.project_results_dir()]
                stale = self._stage_is_stale(key)
                for asset in paths:
                    if self._cached_path_exists(asset):
                        rendered.append((title, asset, "Out of date" if stale else "Ready"))
                if key in {"beam", "plot"}:
                    for folder in self._stage_generated_directories(key):
                        if folder.is_dir():
                            rendered.append(("Export folder", folder, "Out of date" if stale else "Ready"))
        if rendered != self._desk_output_signature:
            self._desk_output_signature = rendered
            self._desk_output_files = [asset for _, asset, _ in rendered]
            self.desk_file_grid.setRowCount(len(rendered))
            for row, (label, asset, state) in enumerate(rendered):
                set_row(self.desk_file_grid, row, (label, asset.name, state))
                self.desk_file_grid.item(row, 2).setForeground(self.desk_state_color("warning" if state == "Out of date" else "ready"))
        self._refresh_output_open_button()

    def _refresh_output_open_button(self) -> None:
        row = self.desk_file_grid.currentRow()
        self.desk_open_selected.setEnabled(0 <= row < len(self._desk_output_files) and bool(self.desk_file_grid.selectedItems()))

    def _open_output_row(self, row: int) -> None:
        if 0 <= row < len(self._desk_output_files):
            asset = self._desk_output_files[row]
            if asset.exists():
                open_in_file_manager(asset)
            else:
                self.refresh_derived_paths()
                self.status("That output is no longer available.")

    def _open_desk_folder(self) -> None:
        if self.active_project_slug:
            open_in_file_manager(self.project_results_dir())

    def _open_pdf_externally(self) -> None:
        self.open_stage_output("datasheet")

    def _show_desk_outputs(self) -> None:
        self.desk_outputs.setCurrentIndex(0)
        self.desk_pdf.clear()

    def review_desk_pdf(self) -> None:
        if not self.active_project_slug:
            return
        path = self.deduced_datasheet_output()
        if not path.is_file():
            self.refresh_derived_paths()
            self.status("Generate the PDF first.")
            return
        self.desk_outputs.setCurrentIndex(1)
        self.desk_pages.setCurrentIndex(DeskPage.OUTPUTS)
        self.desk_pdf.load(path)
        self.desk_pdf.set_freshness(self._desk_pdf_stale)

    def refresh_generation_desk(self) -> None:
        if self._desk_run_project and self._desk_run_project != self.active_project_slug:
            self._desk_run_project = ""
            self._desk_run_plan.clear()
            self._desk_manual_steps.clear()
            self._desk_completed_steps.clear()
            self._desk_start_error = ""
        plan = self.datasheet_build_plan()
        issues = self._run_preflight_issues(list(plan) or ["datasheet"])
        active = self.studio_run_active()
        self.desk_new_project.setEnabled(not active)
        self.desk_apply_preset.setEnabled(bool(self.active_project_slug and not active))
        self.desk_sources.setEnabled(bool(self.active_project_slug and not active))
        preset = self.project_active_preset
        self.desk_active_preset.setText(
            f"{preset} (missing)" if preset and preset not in self.global_presets else (preset or "Built-in defaults")
        )
        self._refresh_desk_sources(issues)
        self._refresh_desk_generate(plan, issues, active)
        pdf_stale = any(key != "adf" for key in plan) or (bool(issues) and list(plan) != ["adf"])
        self._refresh_desk_outputs(pdf_stale)
