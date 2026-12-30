"""An independent, non-activating top-level window, never parented to the game."""

import win32con as wc
import win32gui as gui
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QWidget

STYLES = wc.WS_EX_LAYERED | wc.WS_EX_TRANSPARENT | wc.WS_EX_TOOLWINDOW | 0x08000000


def wrap_text(text, width, height):
    """Measure actual glyphs, fitting two lines before resorting to path scaling."""
    text = " ".join(text.split())
    font = QFont("Segoe UI")
    font.setWeight(QFont.DemiBold)
    start = max(8, round(height * 34 / 94))
    cuts = [i for i, char in enumerate(text) if char == " "]
    cut = min(cuts, key=lambda i: abs(i - len(text) / 2)) if cuts else len(text) // 2
    lines = [text[:cut].rstrip(), text[cut:].lstrip()]
    for px in range(start, 5, -1):
        font.setPixelSize(px)
        measure = QFontMetricsF(font).horizontalAdvance
        available = max(1, width - 12)
        if measure(text) <= available:
            return font, [text]
        if 2 * px * 1.24 <= height - 4 and max(map(measure, lines)) <= available:
            return font, lines
    return font, lines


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
        font, lines = wrap_text(self.text, self.width(), self.height())
        path = QPainterPath()
        for i, line in enumerate(lines):
            row = QPainterPath()
            row.addText(0, 0, font, line)
            row.translate(-row.boundingRect().center().x(), i * font.pixelSize() * 1.24)
            path.addPath(row)
        bounds = path.boundingRect()
        painter.translate(self.width() / 2, self.height() / 2)
        scale = min(
            1,
            (self.width() - 8) / max(1, bounds.width()),
            (self.height() - 4) / max(1, bounds.height()),
        )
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
