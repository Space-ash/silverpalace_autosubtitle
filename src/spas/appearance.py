"""Editable scene preview with the same subtitle bitmap as the game overlay."""

from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QIcon,
    QKeySequence,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .config import (
    ENGLISH_HEIGHT,
    ENGLISH_WIDTH,
    PERCENT,
    REFERENCE_CANVASES,
    ROI_CENTER,
    ROI_HEIGHT,
    ROI_WIDTH,
)
from .geometry import WIDE_CHINESE, Rect
from .overlay import render_frame
from .panel_widgets import card, label

ROI_FIELDS = ("roi_width", "roi_center", "roi_height")
POSITION_FIELDS = ("english_width", "english_height", "english_x", "english_y")
STYLE_FIELDS = ("font", "size", "color", "stroke", "stroke_color", "background", "lines")
APPEARANCE_FIELDS = ROI_FIELDS + POSITION_FIELDS + STYLE_FIELDS
WARNING = "高风险操作。修改中文识别区域可能导致漏字、误识别或字幕闪烁。正常使用不建议调整。"
SHORT_EN = "The ferry is waiting at the old bridge."
LONG_EN = (
    "When the last ferry leaves the harbour, bring your lantern down to the stone bridge. "
    "The watchkeeper will guide everyone across before the lights go out."
)


def qrect(box):
    return QRectF(box.x, box.y, box.w, box.h)


def sample_paths(client, long):
    w, h = client.w, client.h
    font = QFont("Microsoft YaHei UI")
    font.setPixelSize(round(h * 0.023))
    label, body, tail = QPainterPath(), QPainterPath(), QPainterPath()
    label.addText(0, 0, font, "渡口守夜人：")
    body.addText(
        label.boundingRect().right() + h * 0.007,
        0,
        font,
        "过了前面那座石桥，沿着河岸往北走，就能看见" if long else "渡船已经到了。",
    )
    if long:
        tail.addText(body.boundingRect().left(), h * 0.029, font, "灯塔。")
    bounds = label.boundingRect() | body.boundingRect()
    dx = w / 2 - bounds.center().x()
    dy = h * (0.858 if long else 0.883)
    for path in (label, body, tail):
        path.translate(dx, dy)
    return label, body, tail


class Scene(QWidget):
    position_changed = Signal(str, float, float)

    def __init__(self, editor, *, zoomed=False):
        super().__init__()
        self.editor = editor
        self.zoomed = zoomed
        self.view = QRectF()
        self.factor = 1.0
        self.origin = QPointF()
        self.drag = None
        self.bitmap_key = None
        self.bitmap = None
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        self.setMinimumHeight(110 if zoomed else 178)
        self.setMaximumHeight(185 if zoomed else 320)

    def sizeHint(self):
        return QSize(520, 145 if self.zoomed else 265)

    def paintEvent(self, _):
        editor = self.editor
        prefs, client = editor.draft, editor.client()
        area = (
            QRectF(client.w * 0.12, client.h * 0.78, client.w * 0.76, client.h * 0.22)
            if self.zoomed
            else qrect(client)
        )
        self.factor = min(self.width() / area.width(), self.height() / area.height())
        width, height = area.width() * self.factor, area.height() * self.factor
        self.view = QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)
        self.origin = self.view.topLeft() - area.topLeft() * self.factor
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        painter.setClipRect(self.view)
        painter.translate(self.origin)
        painter.scale(self.factor, self.factor)
        w, h = client.w, client.h
        sky = QLinearGradient(0, 0, w, h * 0.25)
        sky.setColorAt(0, QColor("#152435"))
        sky.setColorAt(0.48, QColor("#647884"))
        sky.setColorAt(1, QColor("#d3bc94"))
        painter.fillRect(qrect(client), sky)
        water = QLinearGradient(0, h * 0.62, w, h)
        water.setColorAt(0, QColor("#152b3d"))
        water.setColorAt(1, QColor("#747c76"))
        painter.fillRect(QRectF(0, h * 0.62, w, h * 0.38), water)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor("#263641"))
        painter.drawRect(QRectF(w * 0.11, h * 0.22, w * 0.22, h * 0.39))
        painter.drawRect(QRectF(w * 0.57, h * 0.38, w * 0.33, h * 0.25))
        painter.drawRect(QRectF(w * 0.25, h * 0.59, w * 0.57, h * 0.045))
        painter.setBrush(QColor("#ffe2a9"))
        painter.drawEllipse(QPointF(w * 0.75, h * 0.22), h * 0.05, h * 0.05)

        paths = sample_paths(client, editor.long.isChecked())
        for path, color in zip(paths, ("#f2d185", "#ffffff", "#ffffff"), strict=True):
            painter.strokePath(path, QPen(QColor("#15171a"), h * 0.0025))
            painter.fillPath(path, QColor(color))
        painter.setBrush(QColor("#f3dfac"))
        painter.setPen(Qt.NoPen)
        painter.drawEllipse(QPointF(w / 2, h * 0.895), h * 0.0035, h * 0.0035)

        en = prefs.safe_english(client, adjust=True)
        zh = prefs.crop(client)
        if en:
            text = LONG_EN if editor.long.isChecked() else SHORT_EN
            key = (en.w, en.h, h, prefs.style, editor.fonts.signature(prefs.font), text)
            if key != self.bitmap_key:
                self.bitmap = render_frame(
                    en, text, style=prefs.style, content_height=h, fonts=editor.fonts
                )
                self.bitmap_key = key
            painter.drawImage(qrect(en), self.bitmap)
        bounds = qrect(zh)
        missing = any(
            not path.isEmpty() and not bounds.contains(path.boundingRect()) for path in paths
        )
        self.draw_box(
            painter,
            bounds,
            "#ff917a" if missing else "#efc277",
            "中文漏框" if missing else "中文识别区" + (" · 已锁定" if not editor.unlocked else ""),
        )
        if en:
            self.draw_box(
                painter,
                qrect(en),
                "#91d6ef",
                "英文框" if en == prefs.english(client) else "英文框 · 已避让",
            )
        if en != prefs.english(client):
            self.draw_box(painter, qrect(prefs.english(client)), "#ff917a", "英文草稿越界")
        painter.end()

    def draw_box(self, painter, box, color, caption):
        pen = QPen(QColor(color), 1.3, Qt.DashLine)
        pen.setCosmetic(True)
        painter.setPen(pen)
        painter.setBrush(Qt.NoBrush)
        painter.drawRect(box)
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(max(1, round(10 / self.factor)))
        painter.setFont(font)
        tag = QRectF(
            box.x(),
            max(0, box.y() - 15 / self.factor),
            min(box.width(), 108 / self.factor),
            15 / self.factor,
        )
        painter.fillRect(tag, QColor("#17212b"))
        painter.setPen(QColor(color))
        painter.drawText(tag, Qt.AlignVCenter | Qt.AlignHCenter, caption)

    def mousePressEvent(self, event):
        client = self.editor.client()
        position = (event.position() - self.origin) / self.factor
        prefs = self.editor.draft
        if event.button() == Qt.LeftButton and self.view.contains(event.position()):
            if qrect(prefs.english(client)).contains(position):
                self.drag = ("english", event.position(), prefs.english_x, prefs.english_y)
            elif self.editor.unlocked and qrect(prefs.crop(client)).contains(position):
                self.drag = ("chinese", event.position(), 50, prefs.roi_center)
            if self.drag:
                self.grabMouse()
                self.setCursor(Qt.ClosedHandCursor)
                event.accept()

    def end_drag(self):
        if self.drag:
            self.drag = None
            self.releaseMouse()
        self.unsetCursor()

    def mouseReleaseEvent(self, _):
        self.end_drag()

    def mouseMoveEvent(self, event):
        if self.drag:
            which, origin, x, y = self.drag
            delta = (event.position() - origin) / self.factor
            client = self.editor.client()
            self.position_changed.emit(
                which, x + delta.x() / client.w * 100, y + delta.y() / client.h * 100
            )


class AppearancePage(QWidget):
    def __init__(self, preferences, defaults, current_client, apply, fonts, scroll):
        super().__init__()
        self.baseline = self.draft = preferences
        self.defaults = defaults
        self.current_client = current_client
        self.apply = apply
        self.fonts, self.scroll = fonts, scroll
        self.controls = {}
        self.clear = set()
        self.unlocked = False
        self.last_client = self.last_selected = None
        self.toolbar = QWidget()
        actions = QHBoxLayout(self.toolbar)
        actions.setContentsMargins(16, 12, 16, 0)
        actions.addWidget(label("字幕样式", "title"))
        actions.addStretch()
        self.save_button = QPushButton("应用")
        self.save_button.setObjectName("primary")
        self.save_button.clicked.connect(self.save)
        self.cancel_button = QPushButton("取消")
        self.cancel_button.clicked.connect(self.discard)
        restore = QPushButton("恢复默认")
        restore.clicked.connect(lambda: self.restore(POSITION_FIELDS + STYLE_FIELDS))
        for button in (restore, self.cancel_button, self.save_button):
            actions.addWidget(button)
        escape = QShortcut(QKeySequence("Esc"), self)
        escape.setContext(Qt.WindowShortcut)
        escape.activated.connect(self.discard)

        layout = self.columns = QBoxLayout(QBoxLayout.TopToBottom, self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setAlignment(Qt.AlignTop)
        preview = QWidget()
        preview_layout = QVBoxLayout(preview)
        preview_layout.setContentsMargins(0, 0, 0, 0)
        options = QHBoxLayout()
        self.aspect = QComboBox()
        self.aspect.addItems(("16:9", "16:10", "当前窗口"))
        self.aspect.setToolTip("未找到当前窗口时使用 16:9")
        self.aspect.currentIndexChanged.connect(self.redraw)
        self.long = QCheckBox("长句")
        self.long.toggled.connect(self.redraw)
        self.zoom = QCheckBox("放大底部")
        for widget in (self.aspect, self.long, self.zoom):
            options.addWidget(widget)
        options.addStretch()
        preview_layout.addLayout(options)
        self.scene = Scene(self)
        self.scene.position_changed.connect(self.move_box)
        preview_layout.addWidget(self.scene)
        self.zoom.toggled.connect(self.zoom_preview)
        self.status = label(style="hint")
        preview_layout.addWidget(self.status)
        preview_layout.addStretch()
        layout.addWidget(preview, 1)

        settings = QWidget()
        self.groups = QBoxLayout(QBoxLayout.TopToBottom, settings)
        self.groups.setContentsMargins(0, 0, 0, 0)
        self.groups.setAlignment(Qt.AlignTop)
        style = card(self.groups, "文字样式")
        font = QComboBox()
        font.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        font.setMinimumWidth(100)
        font.currentIndexChanged.connect(self.select_font)
        self.controls["font"] = font
        style.addWidget(font)
        font_actions = QHBoxLayout()
        font_actions.addWidget(QPushButton("导入字体…", clicked=self.import_font))
        font_actions.addWidget(QPushButton("管理字体", clicked=self.manage_fonts))
        style.addLayout(font_actions)
        self.font_status = label(style="hint")
        style.addWidget(self.font_status)
        fields = QGridLayout()
        style.addLayout(fields)
        self.number(fields, 0, "size", "字号", (12, 96), " px")
        self.number(fields, 1, "stroke", "描边宽度", (0, 10), " px")
        for index, (field, title) in enumerate(
            (("color", "字色"), ("stroke_color", "描边颜色")), 2
        ):
            button = QPushButton()
            button.setIconSize(QSize(18, 18))
            button.clicked.connect(lambda _, name=field: self.pick_color(name))
            self.field(fields, index, title, button)
            self.controls[field] = button
        self.number(fields, 4, "background", "背景不透明度", PERCENT, "%")
        self.number(fields, 5, "lines", "最多行数", (1, 2))

        position = card(self.groups, "位置与识别区域")
        fields = QGridLayout()
        position.addLayout(fields)
        self.number(fields, 0, "english_width", "英文宽度", ENGLISH_WIDTH, "%")
        self.number(fields, 1, "english_height", "英文高度", ENGLISH_HEIGHT, "%", decimals=1)
        self.number(fields, 2, "english_x", "横向位置", PERCENT, "%", decimals=1)
        self.number(fields, 3, "english_y", "垂直位置", PERCENT, "%", decimals=1)

        self.unlock_button = QPushButton("解锁中文区域…")
        self.unlock_button.clicked.connect(self.unlock)
        position.addWidget(self.unlock_button)
        self.roi_panel = QWidget()
        roi_layout = QVBoxLayout(self.roi_panel)
        roi_layout.setContentsMargins(0, 0, 0, 0)
        roi_form = QGridLayout()
        roi_layout.addLayout(roi_form)
        self.number(roi_form, 0, "roi_width", "中文宽度", ROI_WIDTH, "%")
        self.number(roi_form, 1, "roi_center", "中文中心高度", ROI_CENTER, "%", decimals=1)
        self.number(roi_form, 2, "roi_height", "中文高度", ROI_HEIGHT, "%")
        presets = QHBoxLayout()
        recommended = QPushButton("恢复推荐区域")
        recommended.clicked.connect(lambda: self.restore(ROI_FIELDS))
        wide = QPushButton("加宽识别区")
        wide.clicked.connect(self.wide_preset)
        presets.addWidget(recommended)
        presets.addWidget(wide)
        roi_layout.addLayout(presets)
        position.addWidget(self.roi_panel)
        layout.addWidget(settings, 1)
        QApplication.instance().installEventFilter(self)
        self.sync()

    def resizeEvent(self, event):
        width = event.size().width()
        self.columns.setDirection(
            QBoxLayout.LeftToRight if width >= 710 else QBoxLayout.TopToBottom
        )
        self.groups.setDirection(
            QBoxLayout.LeftToRight if 535 <= width < 710 else QBoxLayout.TopToBottom
        )
        super().resizeEvent(event)

    def eventFilter(self, watched, event):
        if (
            event.type() == QEvent.Wheel
            and isinstance(watched, QWidget)
            and self.isVisible()
            and self.isAncestorOf(watched)
            and watched.window() == self.window()
        ):
            bar = self.scroll.verticalScrollBar()
            delta = event.pixelDelta().y() or round(
                event.angleDelta().y() / 120 * 3 * bar.singleStep()
            )
            bar.setValue(bar.value() - delta)
            return True
        return super().eventFilter(watched, event)

    def zoom_preview(self, zoomed):
        self.scene.end_drag()
        self.scene.zoomed = zoomed
        self.scene.update()

    @staticmethod
    def field(grid, index, title, widget):
        row, col = divmod(index, 2)
        caption = label(title, "hint")
        caption.setBuddy(widget)
        grid.addWidget(caption, row * 2, col)
        grid.addWidget(widget, row * 2 + 1, col)
        grid.setColumnStretch(col, 1)

    def number(self, form, index, field, title, bounds, suffix="", *, decimals=0):
        widget = QDoubleSpinBox() if decimals else QSpinBox()
        if decimals:
            widget.setDecimals(decimals)
            widget.setSingleStep(0.1)
        widget.setRange(*bounds)
        widget.setSuffix(suffix)
        widget.valueChanged.connect(lambda value: self.edit(field, value))
        self.field(form, index, title, widget)
        self.controls[field] = widget

    def client(self):
        if self.aspect.currentIndex() == 1:
            return REFERENCE_CANVASES[1]
        if self.aspect.currentIndex() == 2 and (selected := self.current_client()):
            return Rect(0, 0, selected.w, selected.h)
        return REFERENCE_CANVASES[0]

    def refresh_client(self):
        current = self.current_client()
        if self.client() != self.last_client or current != self.last_selected:
            self.redraw()

    def valid(self, prefs):
        selected = self.current_client()
        clients = (*REFERENCE_CANVASES, selected) if selected else REFERENCE_CANVASES
        old_geometry = all(
            getattr(prefs, field) == getattr(self.baseline, field)
            for field in ROI_FIELDS + POSITION_FIELDS
        )
        return all(prefs.safe_english(client, adjust=old_geometry) for client in clients)

    def redraw(self):
        self.last_client = self.client()
        self.last_selected = self.current_client()
        dirty = self.draft != self.baseline or bool(self.clear)
        valid = self.valid(self.draft)
        self.save_button.setEnabled(dirty and valid)
        self.cancel_button.setEnabled(dirty or self.unlocked)
        if not valid:
            note = "英文框须位于画面内，并与中文识别区至少相隔画面高度的 0.5%。"
        elif not self.draft.safe_english(self.last_client):
            note = "当前比例下英文框已避让。拖动英文框可保存新的位置。"
        elif self.aspect.currentIndex() == 2 and self.last_selected is None:
            note = "当前没有可用的游戏窗口，预览使用 16:9。"
        else:
            note = "拖动英文框调整位置。" + (" 中文框可上下拖动。" if self.unlocked else "")
        self.status.setText(note)
        self.scene.update()

    def select_font(self, index):
        key = self.controls["font"].itemData(index)
        if key:
            self.controls["font"].setToolTip(self.controls["font"].itemText(index))
            self.edit("font", key)
            self.refresh_font_notice()

    def refresh_font_notice(self):
        key = self.draft.font
        notes = []
        if (
            key not in self.fonts.builtins
            and key not in self.fonts.imported
            and key.casefold() not in self.fonts.system
        ):
            notes.append(f"原字体不可用，暂用 {self.fonts.fallback}。")
        if self.fonts.missing:
            notes.append("内置字体缺失或损坏，建议重新解压完整程序包。")
        if self.fonts.unavailable:
            notes.append(f"{self.fonts.unavailable} 个导入字体无法读取。")
        self.font_status.setText(" ".join(notes))
        self.font_status.setVisible(bool(notes))

    def populate_fonts(self, combo, key):
        combo.clear()
        groups = [("内置字体", [(name, name) for name in self.fonts.builtins])]
        if self.fonts.imported:
            groups.append(
                ("我的字体", [(face.family, name) for name, face in self.fonts.imported.items()])
            )
        if key not in self.fonts.builtins and key not in self.fonts.imported:
            name = self.fonts.system.get(key.casefold(), f"不可用 · {self.fonts.fallback}")
            groups.insert(0, ("当前字体", [(name, key)]))
        for heading, items in groups:
            if items:
                combo.addItem(heading)
                combo.model().item(combo.count() - 1).setEnabled(False)
                for text, value in items:
                    combo.addItem(text, value)
                    combo.setItemData(combo.count() - 1, text, Qt.ToolTipRole)
        combo.setCurrentIndex(combo.findData(key))
        combo.setToolTip(combo.currentText())
        self.refresh_font_notice()

    @staticmethod
    def swatch(widget, value):
        dpr = widget.devicePixelRatioF()
        pixmap = QPixmap(round(18 * dpr), round(18 * dpr))
        pixmap.setDevicePixelRatio(dpr)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setPen(QColor("#818993"))
        painter.setBrush(QColor(value))
        painter.drawRect(QRectF(1, 1, 15, 15))
        painter.end()
        widget.setIcon(QIcon(pixmap))
        widget.setText(value)

    def sync(self):
        for field, widget in self.controls.items():
            value = getattr(self.draft, field)
            blocked = widget.blockSignals(True)
            if field == "font":
                self.populate_fonts(widget, value)
            elif field in ("color", "stroke_color"):
                self.swatch(widget, value)
            else:
                widget.setValue(value)
            widget.blockSignals(blocked)
        self.roi_panel.setVisible(self.unlocked)
        self.unlock_button.setText("锁定并收起中文区域" if self.unlocked else "解锁中文区域…")
        self.redraw()

    def edit(self, field, value):
        if field not in ROI_FIELDS or self.unlocked:
            self.clear.discard(field)
            self.draft = replace(self.draft, **{field: value})
            self.redraw()

    def pick_color(self, field):
        chosen = QColorDialog.getColor(QColor(getattr(self.draft, field)), self, "选择字幕颜色")
        if chosen.isValid():
            self.edit(field, chosen.name())
            self.sync()

    def import_font(self):
        filename, _ = QFileDialog.getOpenFileName(
            self, "导入字幕字体", "", "字幕字体 (*.ttf *.otf)"
        )
        if filename:
            try:
                key = self.fonts.import_font(Path(filename))
            except (OSError, ValueError) as exc:
                reason = str(exc) if isinstance(exc, ValueError) else "无法读取或保存字体文件。"
                QMessageBox.warning(self, "无法导入字体", reason)
            else:
                self.edit("font", key)
                self.sync()

    def manage_fonts(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("管理字幕字体")
        layout = QVBoxLayout(dialog)
        layout.addWidget(label("在这里可移除已导入的副本。原文件和内置字体会保留。"))
        choices = QListWidget()
        for key, face in self.fonts.imported.items():
            item = QListWidgetItem(f"{face.family} · {face.style}", choices)
            item.setData(Qt.UserRole, key)
        layout.addWidget(choices)
        remove = QPushButton("移除选中字体")
        remove.setEnabled(False)
        choices.currentItemChanged.connect(lambda item, _: remove.setEnabled(item is not None))

        def remove_selected():
            item = choices.currentItem()
            if item is not None and self.remove_font(item.data(Qt.UserRole)):
                choices.takeItem(choices.row(item))

        remove.clicked.connect(remove_selected)
        layout.addWidget(remove)
        layout.addWidget(QPushButton("关闭", clicked=dialog.accept))
        dialog.exec()

    def remove_font(self, key):
        fallback = self.fonts.fallback
        selected = key in (self.baseline.font, self.draft.font)
        detail = (
            f"当前正在使用或预览此字体，移除后会改用 {fallback}。"
            if selected
            else "确定移除本地副本？"
        )
        if (
            QMessageBox.question(self, "移除字幕字体", detail, QMessageBox.Yes | QMessageBox.Cancel)
            != QMessageBox.Yes
        ):
            return False
        if self.baseline.font == key:
            saved = replace(self.baseline, font=fallback)
            if not self.apply(saved, set()):
                return False
            self.baseline = saved
        if self.draft.font == key:
            self.draft = replace(self.draft, font=fallback)
            self.clear.discard("font")
        try:
            self.fonts.remove(key)
        except OSError:
            QMessageBox.warning(self, "无法移除字体", "无法删除 SPAS 字体副本。")
            self.sync()
            return False
        self.sync()
        return True

    def unlock(self):
        if self.unlocked:
            self.unlocked = False
            self.scene.end_drag()
            self.sync()
            return
        answer = QMessageBox.warning(
            self, "确认解锁", WARNING, QMessageBox.Yes | QMessageBox.Cancel, QMessageBox.Cancel
        )
        if answer == QMessageBox.Yes:
            self.unlocked = True
            self.sync()

    def restore(self, fields):
        if set(fields).intersection(ROI_FIELDS) and not self.unlocked:
            return
        self.draft = replace(
            self.draft, **{field: getattr(self.defaults, field) for field in fields}
        )
        self.clear.update(fields)
        self.sync()

    def wide_preset(self):
        if self.unlocked:
            width, height, center = WIDE_CHINESE
            self.draft = replace(
                self.draft,
                roi_width=round(width * 100),
                roi_center=center * 100,
                roi_height=round(height * 100),
            )
            self.clear.difference_update(ROI_FIELDS)
            self.sync()

    def move_box(self, which, x, y):
        if which == "english":
            changes = {"english_x": min(100, max(0, x)), "english_y": min(100, max(0, y))}
        elif self.unlocked:
            changes = {"roi_center": min(ROI_CENTER[1], max(ROI_CENTER[0], y))}
        else:
            return
        original = self.draft

        def at(fraction):
            values = {}
            for field, end in changes.items():
                start = getattr(original, field)
                values[field] = round(start + (end - start) * fraction, 1)
            return replace(original, **values)

        # Stop at the first forbidden point, even if the pointer jumped across
        # the Chinese box between two mouse events.
        if not self.valid(original) or not original.safe_english(self.client()):
            if self.valid(at(1)):
                self.draft = at(1)
        else:
            steps = max(
                1, round(max(abs(end - getattr(original, f)) for f, end in changes.items()) * 10)
            )
            for step in range(1, steps + 1):
                candidate = at(step / steps)
                if not self.valid(candidate):
                    break
                self.draft = candidate
        if self.draft != original:
            self.clear.difference_update(changes)
            self.sync()

    def save(self):
        if self.valid(self.draft) and self.apply(self.draft, self.clear):
            self.reset(self.draft)

    def reset(self, preferences):
        self.baseline = preferences
        self.discard()

    def discard(self):
        self.draft = self.baseline
        self.unlocked = False
        self.clear.clear()
        self.scene.end_drag()
        self.sync()
