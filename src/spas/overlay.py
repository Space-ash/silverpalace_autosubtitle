"""Render complete subtitle frames into a non-activating Win32 layered window."""

import ctypes
import logging
from ctypes import wintypes
from dataclasses import dataclass
from time import perf_counter
from zlib import crc32

import win32con as wc
import win32gui as gui
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPainterPath,
    QPen,
    QRawFont,
    QTextLayout,
)

from .geometry import SubtitleStyle
from .subtitle_fonts import builtin_fonts, resolve_font

STYLES = wc.WS_EX_LAYERED | wc.WS_EX_TRANSPARENT | wc.WS_EX_TOOLWINDOW | wc.WS_EX_NOACTIVATE
FONT_WEIGHT = QFont.DemiBold
DEFAULT_STYLE = SubtitleStyle()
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


def wrap_text(text, width, height, font, size, max_lines):
    """Fit physical glyph metrics, preferring the requested size and word boundaries."""
    physical = isinstance(font, QRawFont)
    if not physical:
        font.setWeight(FONT_WEIGHT)

    def layout(px):
        font.setPixelSize(px)
        if physical:
            return wrap_physical(text, width, height, font, max_lines)
        metrics = QFontMetricsF(font)
        if metrics.horizontalAdvance(text) <= width:
            return [text]
        if max_lines < 2 or metrics.height() + px * 1.24 > height:
            return None
        shaped = QTextLayout(text, font)
        shaped.beginLayout()
        first = shaped.createLine()
        first.setLineWidth(width)
        cut = first.textLength()
        shaped.endLayout()
        if 0 < cut < len(text) and metrics.horizontalAdvance(text[cut:].lstrip()) <= width:
            return [text[:cut].rstrip(), text[cut:].lstrip()]
        return None

    if lines := layout(size):
        return lines
    low, high = max(1, round(size * 0.6)), size - 1
    best = None
    while low <= high:
        middle = (low + high) // 2
        if lines := layout(middle):
            best = middle, lines
            low = middle + 1
        else:
            high = middle - 1
    if best:
        font.setPixelSize(best[0])
        return best[1]
    font.setPixelSize(size)
    cut = text.rfind(" ", 0, len(text) // 2 + 1)
    if max_lines == 2 and 0 < cut < len(text):
        return [text[:cut], text[cut + 1 :]]
    return [text]


def physical_run(font, text):
    glyphs = font.glyphIndexesForString(text)
    return glyphs, font.advancesForGlyphIndexes(glyphs, QRawFont.KernedAdvances)


def wrap_physical(text, width, height, font, max_lines):
    _, advances = physical_run(font, text)
    if sum(step.x() for step in advances) <= width:
        return [text]
    if max_lines < 2 or font.ascent() + font.descent() + font.pixelSize() * 1.24 > height:
        return None
    total = cut = 0
    for cut, step in enumerate(advances):
        total += step.x()
        if total > width:
            break
    space = text.rfind(" ", 0, cut + 1)
    cut = space if space > 0 else cut
    if 0 < cut < len(text):
        tail = text[cut:].lstrip()
        if sum(step.x() for step in physical_run(font, tail)[1]) <= width:
            return [text[:cut].rstrip(), tail]
    return None


def subtitle_font(key, fonts):
    if fonts is None:
        system, builtins, _ = builtin_fonts()
        face, legacy = resolve_font(key, system, builtins, {})
    else:
        face, legacy = fonts.resolve(key)
    if face is not None:
        return QRawFont(face.raw)
    return QFont(legacy)


def subtitle_path(font, text):
    path = QPainterPath()
    if isinstance(font, QRawFont):
        glyphs, advances = physical_run(font, text)
        x = 0.0
        for glyph, step in zip(glyphs, advances, strict=True):
            path.addPath(font.pathForGlyph(glyph).translated(x, 0))
            x += step.x()
    else:
        path.addText(0, 0, font, text)
    return path


def render_frame(box, text, *, content_height, style=DEFAULT_STYLE, fonts=None, costs=None):
    started = perf_counter()
    image = QImage(box.w, box.h, QImage.Format_ARGB32_Premultiplied)
    if image.isNull():
        raise RuntimeError("subtitle frame allocation failed")
    # The client, glyphs and layered-window bitmap all use physical pixels.
    # Qt only scales the final image when drawing the panel preview.
    image.fill(Qt.transparent)
    if costs is not None:
        costs["surface_ms"] = (perf_counter() - started) * 1000
    text = " ".join(text.split())
    if not text:
        return image

    width, height = box.w, box.h
    scale = content_height / 1440
    outline = style.stroke * scale
    padding = max(1, round(5 * scale)) + outline
    started = perf_counter()
    font = subtitle_font(style.font, fonts)
    if costs is not None:
        costs["font_ms"] = (perf_counter() - started) * 1000
    wrapping = perf_counter()
    lines = wrap_text(
        text,
        width - 2 * padding,
        height - 2 * padding,
        font,
        max(1, round(style.size * scale)),
        style.lines,
    )
    glyphs = perf_counter()
    path = QPainterPath()
    for i, line in enumerate(lines):
        row = subtitle_path(font, line)
        row.translate(-row.boundingRect().center().x(), i * font.pixelSize() * 1.24)
        path.addPath(row)
    bounds = path.boundingRect()
    if costs is not None:
        costs["wrap_ms"] = (glyphs - wrapping) * 1000
        costs["glyph_ms"] = (perf_counter() - glyphs) * 1000
        costs["layout_ms"] = (perf_counter() - started) * 1000
    painter = QPainter(image)
    painter.setRenderHint(QPainter.Antialiasing)
    if style.background:
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(0, 0, 0, round(255 * style.background / 100)))
        painter.drawRoundedRect(QRectF(0, 0, width, height), 6 * scale, 6 * scale)
    painter.translate(width / 2, height / 2)
    fit = min(
        1,
        max(1, width - 2 * padding) / max(1, bounds.width()),
        max(1, height - 2 * padding) / max(1, bounds.height()),
    )
    painter.scale(fit, fit)
    painter.translate(-bounds.center())
    if outline:
        painter.strokePath(
            path,
            QPen(
                QColor(style.stroke_color),
                2 * outline / fit,
                Qt.SolidLine,
                Qt.RoundCap,
                Qt.RoundJoin,
            ),
        )
    painter.fillPath(path, QColor(style.color))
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
    font_ms: float | None = None
    wrap_ms: float | None = None
    glyph_ms: float | None = None


class Overlay:
    def __init__(self, fonts=None):
        self.fonts = fonts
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
        box = target.client.safe_english(
            target.english, target.chinese, adjust=True, monitor=target.monitor
        )
        if box is None:
            self.hide("unsafe_position")
            return False
        style = target.subtitle_style
        font_signature = self.fonts.signature(style.font) if self.fonts else None
        content = (box, target.dpi, target.client.h, text, style, font_signature)
        if visible and content == self.content:
            self.ticket = ticket
            self.reused = True
            return True
        tag = ticket.trace_id if ticket else context
        trace.debug("display_request %s visible=%s english=%r", tag, visible, text)
        costs = {}
        frame = render_frame(
            box, text, style=style, content_height=target.client.h, fonts=self.fonts, costs=costs
        )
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
            costs.get("font_ms"),
            costs.get("wrap_ms"),
            costs.get("glyph_ms"),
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
