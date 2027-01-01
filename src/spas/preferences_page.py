"""Client appearance, startup behavior and settings controls."""

from PySide6.QtCore import QSignalBlocker, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
)

from . import DISPLAY_VERSION
from .config import BACKEND_IDS, CLOSE_IDS, FIT_IDS
from .panel_theme import THEMES, Toggle, read_background, save_background
from .panel_widgets import card, label, row, set_text


class PreferenceControls:
    def __init__(self, panel, layout):
        self.panel = panel
        appearance = card(layout, "面板外观")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.theme = QComboBox()
        for key, theme in THEMES.items():
            self.theme.addItem(theme.title, key)
        self.theme.activated.connect(lambda: self.change(theme=self.theme.currentData()))
        form.addRow("主题", self.theme)
        self.fit = QComboBox()
        self.fit.addItems(("居中裁切", "完整适配"))
        self.fit.activated.connect(
            lambda: self.change(background_fit=FIT_IDS[self.fit.currentIndex()])
        )
        self.mask = QSpinBox()
        self.mask.setRange(0, 100)
        self.mask.setSuffix("%")
        self.mask.editingFinished.connect(lambda: self.change(background_mask=self.mask.value()))
        form.addRow("图片适配", self.fit)
        form.addRow("遮罩强度", self.mask)
        appearance.addLayout(form)
        choose = QPushButton("选择背景图片…")
        choose.clicked.connect(self.choose_background)
        self.remove = QPushButton("移除背景")
        self.remove.clicked.connect(
            lambda: self.change(background_asset="", background_fit="crop", background_mask=78)
        )
        row(appearance, choose, self.remove)
        self.background_status = label(style="hint")
        appearance.addWidget(self.background_status)

        behavior = card(layout, "运行偏好")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.close = QComboBox()
        self.close.addItems(("关闭时询问", "收起到托盘", "退出程序"))
        self.close.activated.connect(
            lambda: self.change(close_behavior=CLOSE_IDS[self.close.currentIndex()])
        )
        form.addRow("关闭面板", self.close)
        panel.backend = QComboBox()
        panel.backend.addItems(("窗口采集（推荐）", "屏幕采集（DXGI）", "兼容采集（BitBlt）"))
        self.backend_note = label(style="hint")
        panel.backend.activated.connect(self.change_backend)
        form.addRow("画面来源", panel.backend)
        behavior.addLayout(form)
        behavior.addWidget(self.backend_note)
        panel.predict = Toggle("提前显示下一句")
        panel.predict.setToolTip("剧情走向明确时先显示字幕，随后自动核对。")
        panel.predict.toggled.connect(panel.save_preferences)
        behavior.addWidget(panel.predict)
        behavior.addWidget(label("剧情走向明确时先显示字幕，随后自动核对。", "hint"))

        settings = card(layout, "设置与版本")
        panel.reset = QPushButton("恢复默认…")
        panel.reset.clicked.connect(panel.reset_preferences)
        panel.import_settings = QPushButton("导入设置…")
        panel.import_settings.clicked.connect(panel.choose_config_import)
        panel.export_settings = QPushButton("导出设置…")
        panel.export_settings.clicked.connect(panel.choose_config_export)
        row(settings, panel.import_settings, panel.export_settings)
        row(settings, panel.reset)
        settings.addWidget(label(f"SPAS {DISPLAY_VERSION}", "hint"))

        updates = card(layout, "应用更新")
        self.app_auto_check = Toggle("自动检查应用更新")
        self.app_auto_check.toggled.connect(lambda value: self.change(app_auto_check=value))
        updates.addWidget(self.app_auto_check)
        updates.addWidget(label("从 GitHub 获取版本和公告。安装新版由你确认。", "hint"))
        check = QPushButton(
            "检查应用更新", clicked=lambda: panel.application_updates.check(manual=True)
        )
        row(updates, check)
        self.update_status = label(style="hint")
        panel.application_updates.status_changed.connect(
            lambda message: set_text(self.update_status, message)
        )
        updates.addWidget(self.update_status)

    def change_backend(self):
        self.change(backend=BACKEND_IDS[self.panel.backend.currentIndex()])

    def change(self, **values):
        return self.panel.save_panel_preferences(**values)

    def sync(self):
        prefs = self.panel.preferences
        self.theme.setCurrentIndex(self.theme.findData(prefs.theme))
        self.fit.setCurrentIndex(FIT_IDS.index(prefs.background_fit))
        self.mask.setValue(prefs.background_mask)
        self.close.setCurrentIndex(CLOSE_IDS.index(prefs.close_behavior))
        with QSignalBlocker(self.app_auto_check):
            self.app_auto_check.setChecked(prefs.app_auto_check)
        self.set_background_status()
        note = (
            "按游戏窗口取画面，适合日常使用。",
            "按显示器取画面，请避免窗口被遮挡。",
            "其他选项无法取画面时可尝试。",
        )
        set_text(self.backend_note, note[BACKEND_IDS.index(prefs.backend)])

    def set_background_status(self):
        status = ""
        active = bool(self.panel.preferences.background_asset)
        if self.panel.backdrop.missing:
            status = "背景图片无法读取，已显示纯色。可以重选图片。"
        elif active:
            status = "已启用本地背景"
        self.background_status.setVisible(bool(status))
        self.background_status.setText(status)
        self.remove.setEnabled(active)
        self.fit.setEnabled(active)
        self.mask.setEnabled(active)

    def choose_background(self):
        filename, _ = QFileDialog.getOpenFileName(
            self.panel, "选择背景图片", "", "图片 (*.png *.jpg *.jpeg *.webp)"
        )
        if not filename:
            return
        from pathlib import Path

        try:
            picture = read_background(Path(filename))
        except (ValueError, OSError):
            QMessageBox.warning(
                self.panel, "无法使用图片", "请选择可读取且尺寸较小的 PNG、JPEG 或 WebP。"
            )
            return
        dialog = QDialog(self.panel)
        dialog.setWindowTitle("预览背景")
        layout = QVBoxLayout(dialog)
        preview = QLabel(alignment=Qt.AlignCenter)
        preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        preview.setMinimumSize(260, 180)
        image = QPixmap()
        image.loadFromData(picture, "JPEG")
        preview.setPixmap(image.scaled(540, 260, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        layout.addWidget(preview)
        buttons = QDialogButtonBox(QDialogButtonBox.Apply | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Apply).setText("使用这张图片")
        buttons.button(QDialogButtonBox.Apply).clicked.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        dialog.resize(550, 310)
        if dialog.exec() != QDialog.Accepted:
            return
        try:
            asset = save_background(self.panel.config.path.parent, picture)
        except OSError:
            QMessageBox.warning(self.panel, "无法保存背景", "请检查本地数据目录的写入权限。")
            return
        if not self.change(background_asset=asset.name):
            asset.unlink(missing_ok=True)
