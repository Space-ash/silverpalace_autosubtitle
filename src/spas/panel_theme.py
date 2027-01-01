"""Panel palettes, background assets and a keyboard-accessible toggle."""

from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from uuid import uuid4

from PIL import Image, ImageOps
from PySide6.QtCore import Property, QEasingCurve, QPointF, QPropertyAnimation, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFontMetrics, QImage, QPainter, QPalette, QPen
from PySide6.QtWidgets import QCheckBox, QSizePolicy


@dataclass(frozen=True)
class Theme:
    title: str
    window: str
    card: str
    accent: str
    text: str
    muted: str
    border: str
    control: str
    hover: str
    selected: str
    error: str
    disabled: str

    @property
    def accent_text(self):
        c = QColor(self.accent)
        lightness = 0.2126 * c.red() + 0.7152 * c.green() + 0.0722 * c.blue()
        return "#151c24" if lightness > 150 else "#ffffff"

    def stylesheet(self):
        return f"""
        QWidget {{ color:{self.text}; font: 14px 'Microsoft YaHei UI'; }}
        QFrame#sidebar, QFrame#card, QMenu {{ background:{self.card}; border:1px solid {self.border}; }}
        QFrame#sidebar {{ border:0; border-right:1px solid {self.border}; }}
        QFrame#card {{ border-radius:12px; }}
        QLabel {{ background:transparent; }}
        QLabel#brand {{ color:{self.accent}; font-size:22px; font-weight:700; }}
        QLabel#title {{ font-size:27px; font-weight:700; background:{self.window};
            border-radius:8px; padding:3px 8px; }}
        QLabel#section {{ font-size:16px; font-weight:600; }}
        QLabel#hint {{ color:{self.muted}; }}
        QLabel#gold {{ color:{self.accent}; font-weight:600; }}
        QLabel#error {{ color:{self.error}; }}
        QComboBox, QPushButton, QAbstractSpinBox, QLineEdit, QTextBrowser, QPlainTextEdit {{
            color:{self.text}; background:{self.control}; border:1px solid {self.border};
            padding:6px 9px; border-radius:6px; }}
        QComboBox QAbstractItemView {{ background:{self.card}; color:{self.text};
            selection-background-color:{self.selected}; selection-color:{self.text}; }}
        QComboBox:hover, QPushButton:hover {{ background:{self.hover}; }}
        QPushButton#nav {{ text-align:left; border:1px solid transparent; background:transparent; }}
        QPushButton#nav:hover {{ background:{self.hover}; }}
        QPushButton#nav:checked {{ background:{self.selected}; border-left:3px solid {self.accent}; }}
        QPushButton#primary {{ background:{self.accent}; border-color:{self.accent};
            color:{self.accent_text}; font-weight:700; }}
        QPushButton:disabled, QPushButton#primary:disabled, QComboBox:disabled, QLineEdit:disabled {{
            color:{self.disabled}; background:{self.control}; border-color:{self.border}; }}
        QPushButton:focus, QComboBox:focus, QLineEdit:focus, QAbstractSpinBox:focus {{
            border-color:{self.accent}; }}
        QLabel#image {{ background:{self.control}; border-radius:6px; color:{self.muted}; }}
        QTabBar::tab {{ padding:6px; color:{self.muted}; }}
        QTabBar::tab:selected, QMenu::item:selected {{ background:{self.selected}; color:{self.text}; }}
        QTabWidget::pane {{ border:1px solid {self.border}; }}
        QScrollArea, QScrollArea > QWidget > QWidget {{ border:0; background:transparent; }}
        """


THEMES = {
    "gold": Theme(
        "夜幕金",
        "#10161e",
        "#1b2531",
        "#e9c68d",
        "#eff2f6",
        "#b6c2ce",
        "#415164",
        "#243141",
        "#314254",
        "#303d4e",
        "#ffafa1",
        "#97a5b5",
    ),
    "mist": Theme(
        "雾蓝",
        "#eff4fc",
        "#ffffff",
        "#315fca",
        "#172641",
        "#485b78",
        "#adc1dd",
        "#e9f0fc",
        "#dae7fb",
        "#d9e7fb",
        "#9d302e",
        "#576782",
    ),
    "pine": Theme(
        "松青",
        "#102322",
        "#1a3432",
        "#77d3b3",
        "#edf9f5",
        "#bad8d0",
        "#48716b",
        "#23413e",
        "#2d524e",
        "#325652",
        "#ffb6a6",
        "#a4c3be",
    ),
    "warm": Theme(
        "暖白",
        "#f7f3ec",
        "#fffdfc",
        "#935138",
        "#33261e",
        "#674f42",
        "#c9afa0",
        "#f6ece5",
        "#efe0d3",
        "#f1e4da",
        "#a32f28",
        "#786354",
    ),
}


class Toggle(QCheckBox):
    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setAccessibleName(text)
        self.setCursor(Qt.PointingHandCursor)
        self.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Fixed)
        self.setMinimumHeight(30)
        self._position = 0.0
        self.theme = THEMES["gold"]
        self.animation = QPropertyAnimation(self, b"thumb", self)
        self.animation.setDuration(120)
        self.animation.setEasingCurve(QEasingCurve.OutCubic)
        self.toggled.connect(self.animate)

    @Property(float)
    def thumb(self):
        return self._position

    @thumb.setter
    def thumb(self, value):
        self._position = value
        self.update()

    def setChecked(self, checked):
        super().setChecked(checked)
        if self.signalsBlocked():
            self.animation.stop()
            self.thumb = float(checked)

    def animate(self, checked):
        self.animation.stop()
        if not self.isVisible():
            self.thumb = float(checked)
            return
        self.animation.setStartValue(self.thumb)
        self.animation.setEndValue(float(checked))
        self.animation.start()

    def hitButton(self, point):
        return self.rect().contains(point)

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        theme = self.theme
        y = (self.height() - 24) / 2
        track = QRectF(2, y, 44, 24)
        color = QColor(theme.accent if self.isChecked() else "#748399")
        painter.setOpacity(1 if self.isEnabled() else 0.52)
        painter.setBrush(color)
        painter.setPen(QPen(QColor(theme.accent), 1.5) if self.hasFocus() else Qt.NoPen)
        painter.drawRoundedRect(track, 12, 12)
        center = QPointF(14 + self.thumb * 20, y + 12)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#ffffff"))
        painter.drawEllipse(center, 8.5, 8.5)
        painter.setBrush(color)
        painter.drawEllipse(center, 4, 4)
        painter.setPen(QColor(theme.text if self.isEnabled() else theme.disabled))
        text = QFontMetrics(self.font()).elidedText(self.text(), Qt.ElideRight, self.width() - 58)
        painter.drawText(QRect(55, 0, self.width() - 55, self.height()), Qt.AlignVCenter, text)


MAX_FILE = 20 * 1024**2
MAX_PIXELS = 20_000_000


def read_background(path):
    if path.stat().st_size > MAX_FILE:
        raise ValueError("图片超过 20 MiB，请选择较小的图片。")
    with Image.open(path) as original:
        if (
            original.format not in {"PNG", "JPEG", "WEBP"}
            or original.width * original.height > MAX_PIXELS
        ):
            raise ValueError("请选择 2000 万像素以内的 PNG、JPEG 或 WebP 图片。")
        picture = ImageOps.exif_transpose(original).convert("RGB")
        picture.thumbnail((2560, 1600), Image.Resampling.LANCZOS)
        result = BytesIO()
        picture.save(result, "JPEG", quality=90)
        return result.getvalue()


def save_background(root, picture):
    folder = root / "backgrounds"
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f"{uuid4().hex}.jpg"
    try:
        target.write_bytes(picture)
    except OSError:
        target.unlink(missing_ok=True)
        raise
    return target


class Backdrop:
    def __init__(self, root):
        self.root = root
        self.asset = None
        self.image = QImage()
        self.cached = QImage()
        self.key = None
        self.missing = False

    def load(self, asset, *, force=False):
        if not force and asset == self.asset:
            return
        self.asset = asset
        self.image = QImage()
        self.key = None
        if asset:
            try:
                self.image = QImage.fromData(
                    read_background(self.root / "backgrounds" / Path(asset)), "JPEG"
                )
            except (ValueError, OSError, Image.DecompressionBombError):
                pass
        self.missing = bool(asset) and self.image.isNull()

    def paint(self, widget, preferences):
        theme = THEMES[preferences.theme]
        painter = QPainter(widget)
        painter.fillRect(widget.rect(), QColor(theme.window))
        if self.image.isNull():
            return
        ratio = widget.devicePixelRatioF()
        key = widget.size(), ratio, preferences.background_fit
        if key != self.key:
            aspect = (
                Qt.KeepAspectRatioByExpanding
                if preferences.background_fit == "crop"
                else Qt.KeepAspectRatio
            )
            self.cached = self.image.scaled(widget.size() * ratio, aspect, Qt.SmoothTransformation)
            self.cached.setDevicePixelRatio(ratio)
            self.key = key
        center = (widget.size() - self.cached.deviceIndependentSize().toSize()) / 2
        painter.drawImage(center.width(), center.height(), self.cached)
        mask = QColor(theme.window)
        mask.setAlphaF(preferences.background_mask / 100)
        painter.fillRect(widget.rect(), mask)


def apply_theme(widget, theme):
    palette = widget.palette()
    for role, color in (
        (QPalette.Window, theme.window),
        (QPalette.WindowText, theme.text),
        (QPalette.Base, theme.card),
        (QPalette.Text, theme.text),
        (QPalette.Button, theme.control),
        (QPalette.Highlight, theme.selected),
        (QPalette.HighlightedText, theme.text),
    ):
        palette.setColor(role, QColor(color))
    widget.setPalette(palette)
    widget.setStyleSheet(theme.stylesheet())
    for toggle in widget.findChildren(Toggle):
        toggle.theme = theme
        toggle.update()
