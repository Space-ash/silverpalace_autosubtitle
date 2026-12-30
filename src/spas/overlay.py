"""Render complete subtitle frames into a non-activating Win32 layered window."""

import ctypes
import logging
from ctypes import wintypes
from time import perf_counter
from zlib import crc32

import win32con as wc
import win32gui as gui
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

STYLES = wc.WS_EX_LAYERED | wc.WS_EX_TRANSPARENT | wc.WS_EX_TOOLWINDOW | wc.WS_EX_NOACTIVATE
trace = logging.getLogger("spas.subtitle.overlay")


class BitmapHeader(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("width", wintypes.LONG),
        ("height", wintypes.LONG),
        ("planes", wintypes.WORD),
        ("bit_count", wintypes.WORD),
        ("compression", wintypes.DWORD),
        ("image_size", wintypes.DWORD),
        ("x_pixels_per_meter", wintypes.LONG),
        ("y_pixels_per_meter", wintypes.LONG),
        ("colors_used", wintypes.DWORD),
        ("colors_important", wintypes.DWORD),
    ]


create_dib = ctypes.WinDLL("gdi32", use_last_error=True).CreateDIBSection
create_dib.argtypes = (
    wintypes.HDC,
    ctypes.POINTER(BitmapHeader),
    wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    wintypes.HANDLE,
    wintypes.DWORD,
)
create_dib.restype = wintypes.HBITMAP


def submit_frame(hwnd, box, image):
    dc = gui.CreateCompatibleDC(0)
    try:
        # A negative height matches QImage's top-to-bottom BGRA byte order.
        header = BitmapHeader(ctypes.sizeof(BitmapHeader), box.w, -box.h, 1, 32)
        address = ctypes.c_void_p()
        bitmap = create_dib(
            dc, ctypes.byref(header), wc.DIB_RGB_COLORS, ctypes.byref(address), None, 0
        )
        if not bitmap:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            previous = gui.SelectObject(dc, bitmap)
            try:
                size = image.sizeInBytes()
                pixels = (ctypes.c_ubyte * size).from_buffer(image.bits())
                ctypes.memmove(address, pixels, size)
                gui.UpdateLayeredWindow(
                    hwnd,
                    0,
                    (box.x, box.y),
                    (box.w, box.h),
                    dc,
                    (0, 0),
                    0,
                    (wc.AC_SRC_OVER, 0, 255, wc.AC_SRC_ALPHA),
                    wc.ULW_ALPHA,
                )
            finally:
                gui.SelectObject(dc, previous)
        finally:
            gui.DeleteObject(bitmap)
    finally:
        gui.DeleteDC(dc)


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


def render_frame(box, dpi, text):
    image = QImage(box.w, box.h, QImage.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise RuntimeError("subtitle frame allocation failed")
    ratio = dpi / 96
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.transparent)
    if not text:
        return image

    width, height = box.w / ratio, box.h / ratio
    font, lines = wrap_text(text, width, height)
    path = QPainterPath()
    for i, line in enumerate(lines):
        row = QPainterPath()
        row.addText(0, 0, font, line)
        row.translate(-row.boundingRect().center().x(), i * font.pixelSize() * 1.24)
        path.addPath(row)
    bounds = path.boundingRect()
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    painter.translate(width / 2, height / 2)
    scale = min(
        1,
        max(1, width - 8) / max(1, bounds.width()),
        max(1, height - 4) / max(1, bounds.height()),
    )
    painter.scale(scale, scale)
    painter.translate(-bounds.center())
    painter.strokePath(
        path,
        QPen(QColor("black"), max(2, height * 4 / 94), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin),
    )
    painter.fillPath(path, QColor("white"))
    painter.end()
    return image


class Overlay:
    def __init__(self):
        self.hwnd = None
        self.frame = None
        self.content = None
        self.painted_at = self.presented_at = None

    def isVisible(self):
        return bool(self.hwnd and gui.IsWindowVisible(self.hwnd))

    def display(self, target, text, *, ticket=None, context="-"):
        visible = self.isVisible()
        if not visible and not text:
            return True
        box = target.client.english
        content = (box, target.dpi, text, ticket)
        if visible and content == self.content:
            return True
        tag = ticket.trace_id if ticket else context
        trace.debug("display_request %s visible=%s english=%r", tag, visible, text)
        frame = render_frame(box, target.dpi, text)
        self.painted_at = perf_counter()
        if self.hwnd is None:
            self.hwnd = gui.CreateWindowEx(
                STYLES, "Static", "", wc.WS_POPUP, box.x, box.y, box.w, box.h, 0, 0, 0, None
            )
        # Windows receives the full surface before the HWND can become visible.
        # A Qt backing store or queued WM_PAINT cannot flush an older subtitle.
        submit_frame(self.hwnd, box, frame)
        self.frame, self.content = frame, content
        if trace.isEnabledFor(logging.DEBUG):
            trace.debug(
                "layer_submit %s visible=%s size=%dx%d pixels_crc32=%08x english=%r",
                tag,
                visible,
                box.w,
                box.h,
                crc32(frame.constBits()),
                text,
            )
        if not visible:
            gui.SetWindowPos(
                self.hwnd,
                wc.HWND_TOPMOST,
                0,
                0,
                0,
                0,
                wc.SWP_NOACTIVATE | wc.SWP_NOMOVE | wc.SWP_NOSIZE | wc.SWP_SHOWWINDOW,
            )
            trace.debug("visibility %s visible=%s reason=show", tag, self.isVisible())
        self.presented_at = perf_counter()
        return gui.GetWindowLong(self.hwnd, wc.GWL_EXSTYLE) & STYLES == STYLES

    def hide(self, reason="hide"):
        if self.isVisible():
            ticket = self.content[-1] if self.content else None
            gui.ShowWindow(self.hwnd, wc.SW_HIDE)
            trace.debug(
                "visibility %s visible=%s reason=%s",
                ticket.trace_id if ticket else "-",
                self.isVisible(),
                reason,
            )
        self.frame = self.content = None

    def close(self):
        self.hide("close")
        if self.hwnd is not None:
            gui.DestroyWindow(self.hwnd)
            self.hwnd = None


def test_sentence(count):
    lines = ("The lanterns are still burning.", "Meet me at the old bridge.")
    return f"{lines[count % 2]}   ·   {count:03d}"
