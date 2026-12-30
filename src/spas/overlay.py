"""An independent, non-activating top-level window, never parented to the game."""

import win32con as wc
import win32gui as gui
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

STYLES = wc.WS_EX_LAYERED | wc.WS_EX_TRANSPARENT | wc.WS_EX_TOOLWINDOW | 0x08000000


class Overlay(QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.text = ""
        self.placement = None

    def display(self, target, text):
        hwnd = int(self.winId())
        old = gui.GetWindowLong(hwnd, wc.GWL_EXSTYLE)
        if old & STYLES != STYLES:
            gui.SetWindowLong(hwnd, wc.GWL_EXSTYLE, old | STYLES)
        box = target.client.english
        place = (hwnd, box, target.dpi)
        if self.placement != place or not self.isVisible():
            self.placement = place
            self.show()
            gui.SetWindowPos(
                hwnd,
                wc.HWND_TOPMOST,
                box.x,
                box.y,
                box.w,
                box.h,
                wc.SWP_NOACTIVATE | wc.SWP_SHOWWINDOW,
            )
        if self.text != text:
            self.text = text
            self.update()
        return gui.GetWindowLong(hwnd, wc.GWL_EXSTYLE) & STYLES == STYLES

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setCompositionMode(QPainter.CompositionMode_Source)
        painter.fillRect(self.rect(), Qt.transparent)
        painter.setCompositionMode(QPainter.CompositionMode_SourceOver)
        font = QFont("Segoe UI")
        font.setWeight(QFont.DemiBold)
        font.setPixelSize(max(8, round(self.height() * 34 / 94)))
        path = QPainterPath()
        path.addText(0, 0, font, self.text)
        bounds = path.boundingRect()
        painter.translate(self.width() / 2, self.height() / 2)
        scale = min(1, (self.width() - 8) / max(1, bounds.width()))
        painter.scale(scale, scale)
        painter.translate(-bounds.center())
        painter.strokePath(
            path,
            QPen(
                QColor("black"),
                max(2, self.height() * 4 / 94),
                Qt.SolidLine,
                Qt.RoundCap,
                Qt.RoundJoin,
            ),
        )
        painter.fillPath(path, QColor("white"))
        painter.end()


def test_sentence(count):
    lines = ("The lanterns are still burning.", "Meet me at the old bridge.")
    return f"{lines[count % 2]}   ·   {count:03d}"
