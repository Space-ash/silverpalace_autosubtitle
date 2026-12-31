"""Render complete subtitle frames into a non-activating Win32 layered window."""

import ctypes
import logging
from ctypes import wintypes
from dataclasses import dataclass
from time import perf_counter
from zlib import crc32

import win32con as wc
import win32gui as gui
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

STYLES = wc.WS_EX_LAYERED | wc.WS_EX_TRANSPARENT | wc.WS_EX_TOOLWINDOW | wc.WS_EX_NOACTIVATE
FONT_FAMILY = "Segoe UI"
FONT_WEIGHT = QFont.DemiBold
FILL = "white"
STROKE = "black"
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
    font = QFont(FONT_FAMILY)
    font.setWeight(FONT_WEIGHT)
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


def render_frame(box, dpi, text, *, costs=None):
    started = perf_counter()
    image = QImage(box.w, box.h, QImage.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise RuntimeError("subtitle frame allocation failed")
    ratio = dpi / 96
    image.setDevicePixelRatio(ratio)
    image.fill(Qt.transparent)
    if costs is not None:
        costs["surface_ms"] = (perf_counter() - started) * 1000
    if not text:
        return image

    width, height = box.w / ratio, box.h / ratio
    started = perf_counter()
    font, lines = wrap_text(text, width, height)
    path = QPainterPath()
    for i, line in enumerate(lines):
        row = QPainterPath()
        row.addText(0, 0, font, line)
        row.translate(-row.boundingRect().center().x(), i * font.pixelSize() * 1.24)
        path.addPath(row)
    bounds = path.boundingRect()
    if costs is not None:
        costs["layout_ms"] = (perf_counter() - started) * 1000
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
        QPen(QColor(STROKE), max(2, height * 4 / 94), Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin),
    )
    painter.fillPath(path, QColor(FILL))
    painter.end()
    return image


@dataclass(frozen=True)
class Presentation:
    dispatch_at: float
    painted_at: float
    layer_started_at: float
    layer_submitted_at: float
    presented_at: float
    surface_ms: float
    layout_ms: float | None
    window_ms: float | None


class Overlay:
    def __init__(self):
        self.hwnd = None
        self.frame = None
        self.content = None
        self.ticket = self.presentation = None
        self.reused = False

    def isVisible(self):
        return bool(self.hwnd and gui.IsWindowVisible(self.hwnd))

    def display(self, target, text, *, ticket=None, context="-"):
        dispatch_at = perf_counter()
        self.presentation = None
        self.reused = False
        visible = self.isVisible()
        text = " ".join(text.split())
        if not visible and not text:
            return True
        box = target.client.english
        content = (box, target.dpi, text, FONT_FAMILY, FONT_WEIGHT, FILL, STROKE)
        if visible and content == self.content:
            self.ticket = ticket
            self.reused = True
            return True
        tag = ticket.trace_id if ticket else context
        trace.debug("display_request %s visible=%s english=%r", tag, visible, text)
        costs = {}
        frame = render_frame(box, target.dpi, text, costs=costs)
        painted_at = perf_counter()
        if self.hwnd is None:
            self.hwnd = gui.CreateWindowEx(
                STYLES, "Static", "", wc.WS_POPUP, box.x, box.y, box.w, box.h, 0, 0, 0, None
            )
            costs["window_ms"] = (perf_counter() - painted_at) * 1000
        # Windows receives the full surface before the HWND can become visible.
        # A Qt backing store or queued WM_PAINT cannot flush an older subtitle.
        layer_started_at = perf_counter()
        submit_frame(self.hwnd, box, frame)
        layer_submitted_at = perf_counter()
        self.frame, self.content = frame, content
        self.ticket = ticket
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
        self.presentation = Presentation(
            dispatch_at,
            painted_at,
            layer_started_at,
            layer_submitted_at,
            perf_counter(),
            costs["surface_ms"],
            costs.get("layout_ms"),
            costs.get("window_ms"),
        )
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
                trace.debug("visibility %s visible=%s reason=show", tag, self.isVisible())
        return gui.GetWindowLong(self.hwnd, wc.GWL_EXSTYLE) & STYLES == STYLES

    def hide(self, reason="hide"):
        if self.isVisible():
            gui.ShowWindow(self.hwnd, wc.SW_HIDE)
            trace.debug(
                "visibility %s visible=%s reason=%s",
                self.ticket.trace_id if self.ticket else "-",
                self.isVisible(),
                reason,
            )
        self.frame = self.content = None
        self.ticket = self.presentation = None
        self.reused = False

    def close(self):
        self.hide("close")
        if self.hwnd is not None:
            gui.DestroyWindow(self.hwnd)
            self.hwnd = None


def test_sentence(count):
    lines = ("The lanterns are still burning.", "Meet me at the old bridge.")
    return f"{lines[count % 2]}   ·   {count:03d}"
