"""Chinese desktop panel for manual listening and local diagnostics."""

import json
import logging
import os
import sys
from dataclasses import replace
from logging.handlers import RotatingFileHandler
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QBoxLayout,
    QButtonGroup,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from win32event import CreateMutex

from . import DISPLAY_VERSION
from .appearance import APPEARANCE_FIELDS, AppearancePage
from .application_updates import ApplicationUpdates
from .config import (
    BACKEND_IDS,
    GENDERS,
    SCHEMA,
    WINDOW_HEIGHT,
    WINDOW_WIDTH,
    Config,
)
from .desktop import Instance, Tray
from .diagnostic_report import export as export_diagnostics
from .game import client_rect, list_windows, window_exists
from .hotkey_page import HotkeyPage, HotkeyTestControls
from .library_page import LibraryControls
from .panel_theme import THEMES, Backdrop, apply_theme
from .panel_widgets import Page, card, label, row, set_text
from .preferences_page import PreferenceControls
from .service import Mode, Service
from .shortcuts import ACTIONS
from .startup import TUTORIAL_REQUEST, data_root
from .subtitle_fonts import FontLibrary
from .tutorial import Tutorial, TutorialState
from .window_icon import WindowIcon, app_icon, set_app_id

INSTALL_MUTEX = r"Local\SpaceAsh.SPAS.Active"


class Panel(QWidget):
    def __init__(self, config=None, *, diagnostics=False, on_exit=None, enable_tray=True):
        super().__init__()
        self.config = config if config is not None else Config()
        self.tutorial_state = TutorialState(self.config.path.with_name("tutorial.ini"))
        self.tutorial = None
        self.preferences = self.config.saved
        self.fonts = FontLibrary(self.config.path.parent)
        self.application_updates = ApplicationUpdates(
            self, self.config.path.with_name("application-updates.ini")
        )
        self.diagnostics = diagnostics
        self.on_exit = on_exit
        self.enable_tray = enable_tray
        self.backdrop = Backdrop(self.config.path.parent)
        self.in_tray = self.exit_requested = False
        self.tray = None
        self.service = Service(self, diagnostics=diagnostics, fonts=self.fonts)
        self.native_icon = WindowIcon()
        self.setWindowTitle("SilverPalace AutoSubtitle · 英语剧情字幕")
        self.setWindowIcon(app_icon())
        self.setMinimumSize(WINDOW_WIDTH[0], WINDOW_HEIGHT[0])

        shell = QHBoxLayout(self)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        sidebar = QFrame()
        sidebar.setObjectName("sidebar")
        sidebar.setFixedWidth(132)
        navigation = QVBoxLayout(sidebar)
        navigation.setContentsMargins(12, 20, 12, 12)
        navigation.addWidget(label("SPAS", "brand"))
        navigation.addWidget(label("英语剧情字幕", "hint"))
        navigation.addSpacing(20)
        shell.addWidget(sidebar)

        self.pages = QStackedWidget()
        self.nav = QButtonGroup(self)
        self.page_widgets, self.nav_buttons = {}, {}
        entries = [
            (Page.HOME, "首页", self.build_status),
            (Page.APPEARANCE, "字幕样式", self.build_appearance),
            (Page.KEYS, "快捷键", self.build_hotkeys),
            (Page.LIBRARY, "台词库", self.build_library),
            (Page.PREFERENCES, "偏好设置", self.build_preferences),
        ]
        if diagnostics:
            entries.append((Page.DIAGNOSTICS, "诊断工具", self.build_diagnostics))
        for page_id, title, populate in entries:
            page = QWidget()
            body = QVBoxLayout(page)
            body.setContentsMargins(16, 14, 16, 14)
            body.setSpacing(10)
            if page_id != Page.APPEARANCE:
                body.addWidget(label(title, "title"))
                populate(body)
            body.addStretch(1)
            scroller = QScrollArea()
            scroller.setWidgetResizable(True)
            scroller.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            scroller.viewport().setAutoFillBackground(False)
            scroller.setWidget(page)
            if page_id == Page.APPEARANCE:
                container = QWidget()
                section = QVBoxLayout(container)
                section.setContentsMargins(0, 0, 0, 0)
                self.build_appearance(section, body, scroller)
            else:
                container = scroller
            self.pages.addWidget(container)
            self.page_widgets[page_id] = scroller
            scroller.setProperty("pageContainer", container)
            link = QPushButton(title)
            link.setObjectName("nav")
            link.setCheckable(True)
            self.nav.addButton(link)
            self.nav_buttons[page_id] = link
            link.clicked.connect(lambda _, selected=page_id: self.go(selected))
            navigation.addWidget(link)
        navigation.addStretch(1)
        tutorial = QPushButton("使用教程", clicked=self.show_tutorial)
        navigation.addWidget(tutorial)
        self.page_id = Page.HOME
        self.nav_buttons[self.page_id].setChecked(True)
        shell.addWidget(self.pages, 1)

        self.last_reading = None
        self.apply_preferences()
        self.populate()
        self.ui_timer = QTimer(self)
        self.ui_timer.timeout.connect(self.refresh_ui)
        self.ui_timer.start(450)
        if enable_tray and QSystemTrayIcon.isSystemTrayAvailable():
            self.tray = Tray(self)
            self.tray.show()

    def go(self, page_id):
        if page_id != self.page_id and page_id in self.page_widgets:
            self.page_id = page_id
            self.nav_buttons[page_id].setChecked(True)
            self.pages.setCurrentWidget(self.page_widgets[page_id].property("pageContainer"))
            self.page_changed(page_id)
            self.refresh_ui()

    def build_status(self, layout):
        controls = card(layout, "英文字幕")
        self.state = label(style="gold")
        controls.addWidget(self.state)
        self.library_summary = label(style="hint")
        controls.addWidget(self.library_summary)
        self.notice = label(style="error")
        controls.addWidget(self.notice)
        self.start = QPushButton()
        self.start.setObjectName("primary")
        self.start.clicked.connect(self.primary_action)
        self.pause = QPushButton("暂停")
        self.pause.clicked.connect(self.pause_or_resume)
        self.hide_text = QPushButton("隐藏字幕")
        self.hide_text.clicked.connect(self.service.toggle_subtitles)
        row(controls, self.start, self.pause, self.hide_text)

        self.home_settings = QBoxLayout(QBoxLayout.TopToBottom)
        layout.addLayout(self.home_settings)
        connection = card(self.home_settings, "游戏窗口")
        self.connection = label(style="hint")
        self.windows = QComboBox()
        self.windows.setMinimumContentsLength(10)
        self.windows.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        self.windows.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.windows.activated.connect(self.select_window)
        self.refresh = QPushButton("刷新")
        self.refresh.clicked.connect(self.populate)
        window_row = QHBoxLayout()
        window_row.addWidget(self.windows, 1)
        window_row.addWidget(self.refresh)
        connection.addLayout(window_row)
        connection.addWidget(self.connection)

        role = card(self.home_settings, "侦探")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.player = QLineEdit()
        self.player.setMaxLength(48)
        self.player.setPlaceholderText("留空时自动识别")
        self.player.setAccessibleName("侦探名字（选填）")
        self.player.editingFinished.connect(self.save_preferences)
        form.addRow("名字（选填）", self.player)
        self.gender = QComboBox()
        self.gender.addItems(("自动", "男", "女"))
        self.gender.currentIndexChanged.connect(self.save_preferences)
        form.addRow("性别", self.gender)
        role.addLayout(form)

        recent = card(layout)
        self.recent_button = QPushButton("最近对白")
        self.recent_button.setCheckable(True)
        self.recent_button.setChecked(True)
        recent.addWidget(self.recent_button)
        self.recent_body = QWidget()
        recent_body = QVBoxLayout(self.recent_body)
        recent_body.setContentsMargins(0, 0, 0, 0)
        self.recent_zh = label()
        self.recent_en = label(style="hint")
        for widget in (self.recent_zh, self.recent_en):
            recent_body.addWidget(widget)
        recent.addWidget(self.recent_body)
        self.recent_button.toggled.connect(self.recent_body.setVisible)
        self.recent_button.toggled.connect(self.refresh_ui)

    def build_preferences(self, layout):
        self.preference_controls = PreferenceControls(self, layout)

    def build_library(self, layout):
        self.library_controls = LibraryControls(self, layout)

    def build_diagnostics(self, layout):
        diagnostics = card(layout, "采集与识别诊断")
        self.test_mode = QComboBox()
        for text, mode in (
            ("仅测试字幕图层", Mode.SUBTITLE_TEST),
            ("仅采集中文区域", Mode.CAPTURE_TEST),
            ("采集 + 测试字幕", Mode.COMBINED_TEST),
        ):
            self.test_mode.addItem(text, mode)
        self.test_button = QPushButton("开始窗口测试")
        self.test_button.clicked.connect(self.window_test)
        row(diagnostics, self.test_mode, self.test_button)
        self.stats = label(style="hint")
        diagnostics.addWidget(self.stats)
        self.tabs = QTabWidget()
        diagnostics.addWidget(self.tabs)
        frames = QWidget()
        frames_layout = QVBoxLayout(frames)
        self.frame_preview = label("暂无活动画面", "image")
        self.frame_preview.setAlignment(Qt.AlignCenter)
        self.frame_preview.setFixedHeight(100)
        self.frame_preview.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Fixed)
        frames_layout.addWidget(self.frame_preview)
        calibrate = QPushButton("打开字幕样式校准")
        calibrate.clicked.connect(lambda: self.go(Page.APPEARANCE))
        row(frames_layout, calibrate)
        frames_layout.addStretch()
        self.tabs.addTab(frames, "中文区域")
        self.detail = QTextBrowser()
        self.tabs.addTab(self.detail, "识别详情")
        self.latency_view = QTextBrowser()
        self.tabs.addTab(self.latency_view, "字幕延迟")
        self.timeline_view = QTextBrowser()
        self.tabs.addTab(self.timeline_view, "字幕事件")
        offline = QWidget()
        offline_layout = QVBoxLayout(offline)
        self.sample = QPushButton("识别自制样图")
        self.sample.clicked.connect(lambda: self.submit_image(None))
        self.file = QPushButton("选择中文裁图…")
        self.file.clicked.connect(lambda: self.choose_image(full=False))
        row(offline_layout, self.sample, self.file)
        self.full_image = QPushButton("选择完整游戏画面…")
        self.full_image.clicked.connect(lambda: self.choose_image(full=True))
        row(offline_layout, self.full_image)
        self.result = label(style="hint")
        offline_layout.addWidget(self.result)
        offline_layout.addStretch()
        self.tabs.addTab(offline, "单图测试")
        self.frames = frames
        self.tabs.currentChanged.connect(self.refresh_ui)
        self.key_test = HotkeyTestControls(
            self.service,
            lambda: self.identity,
            lambda: window_exists(self.identity),
            lambda: self.preferences.shortcuts(),
        )
        diagnostics.addWidget(self.key_test)
        recognize_again = QPushButton("立即重新识别")
        recognize_again.clicked.connect(self.service.recognize_again)
        row(diagnostics, recognize_again)
        save_report = QPushButton("导出脱敏诊断…")
        save_report.clicked.connect(self.save_diagnostics)
        row(diagnostics, save_report)

    def build_appearance(self, section, body, scroll):
        self.appearance = AppearancePage(
            self.preferences,
            self.config.defaults,
            lambda: client_rect(self.identity),
            self.apply_appearance,
            self.fonts,
            scroll,
        )
        section.addWidget(self.appearance.toolbar)
        section.addWidget(scroll, 1)
        body.insertWidget(0, self.appearance)

    def build_hotkeys(self, layout):
        self.keys = HotkeyPage(
            self.preferences, self.config.defaults, self.service, self.apply_hotkeys
        )
        card(layout).addWidget(self.keys)

    def page_changed(self, page_id):
        if page_id == Page.APPEARANCE:
            self.appearance.reset(self.preferences)
        else:
            self.appearance.discard()
        if page_id == Page.KEYS:
            self.keys.reset(self.preferences)
        else:
            self.keys.discard()
        if page_id != Page.DIAGNOSTICS:
            self.service.end_hotkey_test("离开诊断工具")

    def apply_appearance(self, draft, clear):
        prefs = replace(
            self.current_preferences(),
            **{field: getattr(draft, field) for field in APPEARANCE_FIELDS},
        )
        if not self.config.save(prefs, clear=clear):
            QMessageBox.warning(self, "无法应用", self.config.error or self.config.notice)
            return False
        self.preferences = prefs
        self.service.update_layout(prefs)
        self.refresh_ui()
        return True

    def populate(self, *, keep_selection=True):
        old = self.windows.currentData() if keep_selection else None
        self.windows.clear()
        self.windows.addItem("选择游戏主窗口…")
        matches = []
        for window in list_windows():
            text = window.title or "无标题窗口"
            self.windows.addItem(text, window)
            index = self.windows.count() - 1
            self.windows.setItemData(index, text, Qt.ToolTipRole)
            if window.process.casefold() == self.preferences.process.casefold():
                matches.append(index)
            if old and window.identity == old.identity and window.process == old.process:
                self.windows.setCurrentIndex(index)
        self.ambiguous = len(matches) > 1
        if self.windows.currentIndex() == 0 and len(matches) == 1:
            self.windows.setCurrentIndex(matches[0])
        self.refresh_ui()

    def select_window(self):
        window = self.windows.currentData()
        if window:
            self.preferences = replace(self.preferences, process=window.process)
            self.save_preferences()
        self.refresh_ui()

    def apply_preferences(self):
        prefs = self.preferences
        for widget, setter, value in (
            (self.predict, self.predict.setChecked, prefs.predict),
            (self.gender, self.gender.setCurrentIndex, GENDERS.index(prefs.gender)),
            (self.backend, self.backend.setCurrentIndex, BACKEND_IDS.index(prefs.backend)),
            (self.player, self.player.setText, prefs.name),
        ):
            previously_blocked = widget.blockSignals(True)
            setter(value)
            widget.blockSignals(previously_blocked)
        screen = self.screen().availableGeometry()
        self.resize(min(prefs.width, screen.width()), min(prefs.height, screen.height()))
        self.appearance.reset(prefs)
        self.keys.reset(prefs)
        if self.service.hotkeys.bindings != prefs.shortcuts():
            self.service.restore_hotkeys(prefs)
        self.service.update_layout(prefs)
        self.sync_panel_preferences()

    def current_preferences(self):
        return replace(
            self.preferences,
            predict=self.predict.isChecked(),
            name=self.player.text().strip(),
            gender=GENDERS[self.gender.currentIndex()],
        )

    def save_preferences(self):
        self.preferences = self.current_preferences()
        self.config.save(self.preferences)
        if not self.service.running:
            self.service.update_layout(self.preferences)
        self.refresh_notice()

    def refresh_notice(self):
        message = self.config.error or self.config.notice
        set_text(self.notice, message)
        self.notice.setVisible(bool(message))

    def reset_preferences(self):
        answer = QMessageBox.question(
            self,
            "恢复默认设置",
            "恢复字幕、快捷键、采集、角色和面板的默认设置？",
            QMessageBox.Yes | QMessageBox.No,
        )
        if answer == QMessageBox.Yes:
            self.service.successful_backend = None
            prefs = self.config.defaults
            if not self.apply_config(prefs, clear=SCHEMA):
                return
            self.populate(keep_selection=False)

    def persist_with_hotkeys(self, prefs, clear):
        previous = self.preferences
        if self.config.read_only:
            return self.config.error or self.config.notice
        changed = previous.shortcuts() != prefs.shortcuts()
        if changed and (errors := self.service.install_hotkeys(prefs)):
            return "；".join(map(str, errors)) + "。已恢复原设置。"
        if self.config.save(prefs, clear=clear):
            self.preferences = prefs
            return ""
        if changed:
            self.service.restore_hotkeys(previous)
        return self.config.error

    def apply_hotkeys(self, draft, clear):
        prefs = replace(
            self.current_preferences(),
            **{field: getattr(draft, field) for field, _, _ in ACTIONS.values()},
        )
        error = self.persist_with_hotkeys(prefs, clear)
        if not error:
            self.service.update_layout(prefs)
            self.refresh_ui()
        return error

    def apply_config(self, prefs, *, clear=()):
        if error := self.persist_with_hotkeys(prefs, clear):
            QMessageBox.warning(self, "无法应用", error)
            return False
        self.apply_preferences()
        self.refresh_ui()
        return True

    def choose_config_import(self):
        filename, _ = QFileDialog.getOpenFileName(self, "导入设置", "", "INI (*.ini)")
        if not filename:
            return
        try:
            before = self.current_preferences()
            proposed = self.config.prepare_import(Path(filename), before)
        except (OSError, ValueError) as exc:
            QMessageBox.warning(self, "导入失败", str(exc))
            return
        changes = [
            f"{key}   {getattr(before, field)} → {getattr(proposed, field)}"
            for field, (key, _) in SCHEMA.items()
            if getattr(before, field) != getattr(proposed, field)
        ]
        if not changes:
            QMessageBox.information(self, "导入设置", "导入文件与当前设置相同。")
            return
        review = QMessageBox(
            QMessageBox.Question,
            "预览设置差异",
            "确认应用以下更改？",
            QMessageBox.Yes | QMessageBox.Cancel,
            self,
        )
        review.setTextFormat(Qt.PlainText)
        review.setDetailedText("\n".join(changes))
        review.setDefaultButton(QMessageBox.Cancel)
        if review.exec() == QMessageBox.Yes and self.apply_config(proposed):
            self.populate(keep_selection=before.process == proposed.process)

    def choose_config_export(self):
        filename, _ = QFileDialog.getSaveFileName(
            self, "导出设置", "spas-settings.ini", "INI (*.ini)"
        )
        if filename:
            try:
                self.config.export(Path(filename), self.current_preferences())
            except (OSError, ValueError) as exc:
                QMessageBox.warning(self, "导出失败", str(exc))
            else:
                QMessageBox.information(self, "已导出", "已保存可分享的设置。")

    def primary_action(self):
        if self.service.running:
            self.service.stop()
        elif not self.service.has_library:
            self.restore_panel()
            self.go(Page.LIBRARY)
        elif not window_exists(self.identity):
            self.restore_panel()
            self.go(Page.HOME)
            self.populate()
        else:
            self.begin(Mode.LISTEN)
        self.refresh_ui()

    @property
    def identity(self):
        window = self.windows.currentData()
        return window.identity if window else None

    def begin(self, mode):
        self.select_window()
        self.service.begin(self.identity, mode, self.backend.currentIndex(), self.preferences)
        self.refresh_ui()

    def pause_or_resume(self):
        self.service.pause_or_resume()
        self.refresh_ui()

    def window_test(self):
        if self.service.running:
            if self.service.mode != Mode.LISTEN:
                self.service.stop()
        elif window_exists(self.identity):
            self.begin(self.test_mode.currentData())
        self.refresh_ui()

    def choose_import(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 commissions_dialogues.json", "", "Wiki JSON (*.json)"
        )
        if path:
            self.service.import_file(Path(path))
            self.refresh_ui()

    def show_tutorial(self):
        if self.tutorial is None:
            self.tutorial = Tutorial(self, self.tutorial_state)
            self.tutorial.setAttribute(Qt.WA_DeleteOnClose)
            self.tutorial.finished.connect(self.tutorial_closed)
        self.tutorial.open()

    def show_startup_tutorial(self, *, existing):
        request = self.config.path.with_name(TUTORIAL_REQUEST)
        requested = request.is_file()
        if requested or self.tutorial_state.should_offer(existing=existing):
            self.show_tutorial()
            if requested:
                try:
                    request.unlink(missing_ok=True)
                except OSError:
                    logging.getLogger(__name__).warning("Could not clear tutorial request")

    def tutorial_closed(self):
        self.tutorial = None

    def tutorial_home(self):
        self.go(Page.HOME)

    @staticmethod
    def window_available(identity):
        return window_exists(identity)

    def choose_image(self, *, full=False):
        path, _ = QFileDialog.getOpenFileName(
            self,
            "选择完整画面" if full else "选择只含中文对白的图片",
            "",
            "图片 (*.png *.jpg *.jpeg *.bmp)",
        )
        if path:
            self.submit_image(Path(path), full=full)

    def submit_image(self, path, *, full=False):
        self.service.submit_image(path, full=full)
        self.refresh_ui()

    def remember_backend(self):
        backend = self.service.successful_backend
        if backend is not None:
            self.preferences = replace(self.preferences, backend=BACKEND_IDS[backend])
            self.service.successful_backend = None
            self.save_preferences()

    def sync_panel_preferences(self):
        prefs = self.preferences
        self.backdrop.load(prefs.background_asset)
        if self.property("theme") != prefs.theme:
            apply_theme(self, THEMES[prefs.theme])
            self.setProperty("theme", prefs.theme)
        self.preference_controls.sync()
        self.application_updates.set_enabled(prefs.app_auto_check)
        self.service.configure_library(prefs)
        self.library_controls.sync()
        self.update()

    def save_panel_preferences(self, **values):
        prefs = replace(self.current_preferences(), **values)
        if not self.config.save(prefs):
            self.refresh_notice()
            self.preference_controls.sync()
            QMessageBox.warning(self, "无法保存", self.config.error or self.config.notice)
            return False
        self.preferences = prefs
        self.sync_panel_preferences()
        self.refresh_ui()
        return True

    def paintEvent(self, _):
        self.backdrop.paint(self, self.preferences)

    def resizeEvent(self, event):
        if hasattr(self, "home_settings"):
            direction = (
                QBoxLayout.LeftToRight if event.size().width() >= 860 else QBoxLayout.TopToBottom
            )
            if self.home_settings.direction() != direction:
                self.home_settings.setDirection(direction)
        super().resizeEvent(event)

    def refresh_ui(self):
        service = self.service
        service.poll_jobs()
        self.library_controls.save_rollback_fix()
        if self.tutorial and self.tutorial.isVisible():
            self.tutorial.refresh()
        if service.target is None:
            self.remember_backend()
        if self.in_tray:
            self.check_tray()
            return
        self.application_updates.show_pending()
        connected = window_exists(self.identity)
        active = service.running
        idle = not (active or service.busy)
        listening = active and service.mode == Mode.LISTEN
        for widget in (
            self.windows,
            self.refresh,
            self.predict,
            self.backend,
            self.player,
            self.gender,
            self.reset,
            self.import_settings,
        ):
            widget.setEnabled(idle)
        self.start.setEnabled(active or idle)
        self.pause.setVisible(listening)
        self.pause.setText("继续" if service.paused else "暂停")
        self.hide_text.setVisible(listening)
        self.hide_text.setText("显示字幕" if service.hidden_text else "隐藏字幕")
        self.refresh_notice()
        if connected:
            connection = "已选游戏窗口"
        elif self.identity:
            connection = "窗口已关闭，刷新后重新选择。"
        elif self.ambiguous:
            connection = "找到多个游戏窗口，请选择一个。"
        else:
            connection = "请选择游戏窗口。"
        set_text(self.connection, connection)
        status = "字幕已关闭"
        if active:
            if service.paused:
                status = "已手动暂停"
            elif not connected:
                status = "游戏窗口已关闭"
            elif service.target is None:
                status = (
                    "已暂停，回到游戏后自动继续"
                    if service.entered_foreground
                    else "切回游戏后开始识别"
                )
            else:
                status = "正在识别游戏对白" if listening else "窗口测试中"
                if service.display_issue:
                    status += " · 请检查字幕位置或画面来源"
            if service.hidden_text:
                status += " · 字幕已隐藏"
        elif service.cleanup:
            status = "正在关闭字幕…"
        set_text(self.state, status)
        set_text(
            self.library_summary,
            "台词库已就绪" if service.has_library else "请先获取或导入台词库。",
        )
        command = "开启英文字幕"
        if active:
            command = "关闭英文字幕" if listening else "停止窗口测试"
        elif not service.has_library:
            command = "获取台词库"
        elif not connected:
            command = "查找游戏窗口"
        self.start.setText(command)
        warning = "；".join(map(str, service.hotkey_errors))
        if self.page_id == Page.HOME and self.recent_button.isChecked():
            self.refresh_recent()
        elif self.page_id == Page.DIAGNOSTICS:
            testing = active and not listening
            self.test_button.setEnabled(testing or (idle and connected))
            self.test_button.setText("停止窗口测试" if testing else "开始窗口测试")
            for widget in (self.sample, self.file, self.full_image, self.test_mode):
                widget.setEnabled(idle)
            self.key_test.refresh()
            if self.isVisible() and not self.isMinimized():
                self.refresh_diagnostics(warning)
        elif self.page_id == Page.APPEARANCE:
            self.appearance.refresh_client()
        elif self.page_id == Page.KEYS:
            self.keys.refresh()
        elif self.page_id == Page.LIBRARY:
            self.library_controls.refresh()

    def refresh_recent(self):
        recent = self.service.recent
        if recent is self.last_reading:
            return
        self.last_reading = recent
        if recent:
            result, _, english = recent
            use_line = result.source == "prediction" and result.match and result.match.line
            set_text(self.recent_zh, result.match.line.zh if use_line else result.reading.text)
            set_text(self.recent_en, english)
        else:
            self.recent_zh.clear()
            self.recent_en.clear()

    def refresh_diagnostics(self, warning):
        service = self.service
        snap = service.worker.latest
        target = service.target
        stats = []
        if target:
            stats.append(f"{target.client.w} × {target.client.h} · DPI {target.dpi / 96:.0%}")
        if snap.session:
            stats.append(
                f"{snap.status} · {snap.sequence} 帧 / {snap.changed} 次变化 · {snap.read_ms:.2f} ms"
            )
            if snap.interval_ms is not None:
                stats.append(f"帧间隔 {snap.interval_ms:.0f} ms")
            if snap.boosted:
                stats.append("画面采样加密")
        if not stats:
            stats.append("在首页选择窗口后，切回游戏进行测试。")
        if warning:
            stats.append(warning)
        set_text(self.stats, " · ".join(stats))
        tab = self.tabs.currentWidget()
        if tab is self.frames:
            self.refresh_frame(snap)
        elif tab is self.detail:
            self.refresh_detail()
        elif tab is self.latency_view:
            self.update_report(self.latency_view, service.latency.report())
        elif tab is self.timeline_view:
            events = service.latency.timeline.snapshot()
            text = "\n".join(json.dumps(event, ensure_ascii=False) for event in events[-100:])
            self.update_report(self.timeline_view, text or "等待字幕事件。")
        else:
            set_text(self.result, service.image_result)

    def refresh_frame(self, snap):
        key = (
            snap.session,
            snap.stream,
            snap.sequence,
            snap.image is None,
            self.frame_preview.size(),
        )
        if self.frame_preview.property("snapshot") == key:
            return
        self.frame_preview.setProperty("snapshot", key)
        if snap.image is None:
            set_text(self.frame_preview, "等待新帧" if snap.session else "暂无活动画面")
            return
        frame = snap.image
        height, width, _ = frame.shape
        image = QImage(frame.data, width, height, frame.strides[0], QImage.Format_BGR888)
        self.frame_preview.setPixmap(
            QPixmap.fromImage(image).scaled(
                self.frame_preview.size(), Qt.KeepAspectRatio, Qt.FastTransformation
            )
        )

    def refresh_detail(self):
        recent = self.service.recent
        if not recent:
            self.update_report(self.detail, "等待中文对白。")
            return
        result, state, english = recent
        reading, hit = result.reading, result.match
        line = hit.line if hit else None
        sources = {
            "prediction": "预测待验证",
            "verified": "预测已确认",
            "correction": "OCR 纠正",
            "restored": "OCR 确认仍为原句",
        }
        text = (
            f"{sources.get(result.source, 'OCR')} · {reading.speaker} · "
            f"{line.zh if result.source == 'prediction' and line else reading.text}\n"
            f"{state.status} · {hit.score if hit else 0:.1f} / 100 · ID {line.id if line else '—'}\n"
            f"OCR {reading.confidence:.3f} · 识别 {result.ocr_ms:.0f} ms · "
            f"匹配 {result.match_ms:.1f} ms · 丢弃 {state.discarded} 次\n\n"
            f"{english or '未显示英文'}"
        )
        story = state.story
        if story.confirmed:
            current = story.confirmed.position
            text += (
                f"\n\n任务 {current.task} · 场景 {current.scene} · 已确认 {current.path}"
                f"（节点 {story.confirmed.node or '—'}）\n"
                f"预测 {story.predicted.position.path if story.predicted else '—'}"
                f" · 后继 {story.next_kind or '—'}"
            )
        elif story.scene:
            text += f"\n\n剧情位置待确认 · 缓存任务 {story.scene[0]} · 场景 {story.scene[1]}"
        self.update_report(self.detail, text)

    @staticmethod
    def update_report(view, text):
        if view.property("report") != text:
            scroll = view.verticalScrollBar().value()
            view.setPlainText(text)
            view.setProperty("report", text)
            view.verticalScrollBar().setValue(scroll)

    def save_diagnostics(self):
        if not self.diagnostics:
            return
        filename, _ = QFileDialog.getSaveFileName(
            self, "导出脱敏诊断", "spas-diagnostics.json", "JSON (*.json)"
        )
        if filename:
            try:
                export_diagnostics(Path(filename), self.service.latency)
            except (OSError, ValueError):
                QMessageBox.warning(self, "无法导出", "请选择可写的 JSON 文件。")

    def showEvent(self, event):
        self.sync_native_icon()
        super().showEvent(event)

    def event(self, event):
        result = super().event(event)
        if event.type() in (QEvent.WinIdChange, QEvent.DevicePixelRatioChange) and self.isVisible():
            QTimer.singleShot(0, self, self.sync_native_icon)
        return result

    def sync_native_icon(self):
        if QApplication.platformName() == "windows" and not self.service.closed:
            return self.native_icon.apply(int(self.winId()))
        return False

    def restore_panel(self):
        self.in_tray = False
        if self.isMinimized():
            self.showNormal()
        else:
            self.show()
        self.raise_()
        self.activateWindow()
        self.ui_timer.start(450)
        self.refresh_ui()

    def check_tray(self):
        if self.in_tray and not QSystemTrayIcon.isSystemTrayAvailable():
            self.restore_panel()

    def close_to_tray(self):
        available = self.enable_tray and QSystemTrayIcon.isSystemTrayAvailable()
        behavior = self.preferences.close_behavior
        if self.exit_requested or behavior == "exit":
            return False
        if not available:
            return (
                None
                if behavior == "tray"
                and QMessageBox.question(
                    self,
                    "系统托盘不可用",
                    "现在退出 SPAS？",
                    QMessageBox.Yes | QMessageBox.Cancel,
                    QMessageBox.Cancel,
                )
                != QMessageBox.Yes
                else False
            )
        if behavior == "ask":
            dialog = QMessageBox(
                QMessageBox.Question, "关闭 SPAS", "关闭面板时如何处理字幕？", parent=self
            )
            hide = dialog.addButton("收起到托盘", QMessageBox.AcceptRole)
            exit_ = dialog.addButton("退出程序", QMessageBox.DestructiveRole)
            dialog.addButton("取消", QMessageBox.RejectRole)
            from PySide6.QtWidgets import QCheckBox

            remember = QCheckBox("记住选择")
            remember.setChecked(True)
            dialog.setCheckBox(remember)
            dialog.exec()
            clicked = dialog.clickedButton()
            if clicked not in (hide, exit_):
                return None
            behavior = "tray" if clicked == hide else "exit"
            if remember.isChecked():
                self.save_panel_preferences(close_behavior=behavior)
        return behavior == "tray"

    def exit_program(self):
        self.exit_requested = True
        self.close()

    def closeEvent(self, event):
        if self.service.closed:
            event.accept()
            return
        background = self.close_to_tray()
        if background is None:
            event.ignore()
            return
        if self.tutorial:
            self.tutorial.reject()
        if self.application_updates.notice:
            self.application_updates.notice.reject()
        self.appearance.discard()
        self.keys.discard()
        self.service.end_hotkey_test("面板已关闭")
        if self.service.running and self.service.mode != Mode.LISTEN:
            self.service.stop()
        self.remember_backend()
        size = self.normalGeometry().size() if self.isMaximized() else self.size()
        self.preferences = replace(
            self.preferences,
            width=min(size.width(), WINDOW_WIDTH[1]),
            height=min(size.height(), WINDOW_HEIGHT[1]),
        )
        self.save_preferences()
        if background:
            if self.tray is None:
                self.tray = Tray(self)
                self.tray.show()
            self.in_tray = True
            self.ui_timer.start(1400)
            if self.diagnostics:
                self.frame_preview.clear()
                self.frame_preview.setProperty("snapshot", None)
            self.hide()
            event.ignore()
            return
        self.ui_timer.stop()
        self.application_updates.close()
        if self.tray:
            self.tray.hide()
        self.service.close()
        self.fonts.close()
        self.native_icon.clear()
        event.accept()
        if self.on_exit:
            self.on_exit()


def main():
    set_app_id()
    root = data_root()
    existing = (root / "config.ini").is_file() or (root / "dialogues.sqlite3").is_file()
    root.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=root / "spas.log", encoding="utf-8", level=logging.WARNING)
    diagnostics = "--diagnostics" in sys.argv[1:] or os.environ.get("SPAS_DIAGNOSTICS") == "1"
    if diagnostics and os.environ.get("SPAS_SUBTITLE_TRACE") == "1":
        logger = logging.getLogger("spas.subtitle")
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        handler = RotatingFileHandler(
            root / "subtitle-trace.log", maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(message)s"))
        logger.addHandler(handler)
    app = QApplication(sys.argv)
    app.setApplicationVersion(DISPLAY_VERSION)
    app.setQuitOnLastWindowClosed(False)
    app.setWindowIcon(app_icon())
    panel = None

    def activate():
        if panel:
            panel.restore_panel()

    instance = Instance(root, activate)
    if not instance.open():
        return 0
    mutex = CreateMutex(None, False, INSTALL_MUTEX)
    try:
        panel = Panel(diagnostics=diagnostics, on_exit=app.quit)
        panel.show()
        panel.show_startup_tutorial(existing=existing)
        panel.application_updates.start()
        return app.exec()
    finally:
        if panel and not panel.service.closed:
            panel.exit_program()
        instance.close()
        mutex.Close()
