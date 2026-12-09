from __future__ import annotations

from html import escape

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QToolButton, QWhatsThis


class InfoButton(QToolButton):
    """Show a short explanation beside a Studio control."""

    def __init__(self, title: str, message: str):
        super().__init__()
        self.setObjectName("infoButton")
        self.setText("i")
        self.setFixedSize(24, 24)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setAccessibleName(f"Help for {title}")
        self.setAccessibleDescription(message)
        self.setToolTip(self.accessibleName())
        self.clicked.connect(self._show_help)
        self._help = f"<b>{escape(title)}</b><br>{escape(message)}"

    def _show_help(self) -> None:
        QWhatsThis.showText(self.mapToGlobal(self.rect().bottomLeft()), self._help, self)
