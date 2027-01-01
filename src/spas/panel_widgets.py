"""Small layout helpers shared by the panel pages."""

from enum import StrEnum

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QVBoxLayout


class Page(StrEnum):
    HOME = "home"
    APPEARANCE = "appearance"
    KEYS = "keys"
    LIBRARY = "library"
    PREFERENCES = "preferences"
    DIAGNOSTICS = "diagnostics"


def label(text="", style=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(style)
    widget.setWordWrap(True)
    return widget


def set_text(widget, text):
    if widget.text() != text:
        widget.setText(text)


def row(layout, *widgets):
    line = QHBoxLayout()
    for widget in widgets:
        line.addWidget(widget, 1 if isinstance(widget, QComboBox) else 0)
    line.addStretch()
    layout.addLayout(line)


def card(layout, title=""):
    frame = QFrame()
    frame.setObjectName("card")
    body = QVBoxLayout(frame)
    body.setContentsMargins(13, 10, 13, 10)
    if title:
        body.addWidget(label(title, "section"))
    layout.addWidget(frame)
    return body
