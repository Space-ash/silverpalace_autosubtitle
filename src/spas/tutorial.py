"""Resumable first-run instructions using the desktop's existing library service."""

from pathlib import Path

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QLineEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from . import PROJECT_URL
from .config import read_ini, write_ini
from .panel_theme import THEMES, apply_theme
from .panel_widgets import Page, card, label, row, set_text
from .shortcuts import ACTIONS

VERSION = 2
TITLES = ("准备游戏", "准备台词库", "开启英文字幕", "快捷键与问题反馈")


class TutorialState:
    def __init__(self, path):
        self.path = path
        self.step, self.status, self.read_only = 0, "", False
        try:
            values = read_ini(path)
            version = int(values["version"])
            if version > VERSION:
                self.read_only = True
            elif version in (1, VERSION):
                step, status = int(values["step"]), values["status"]
                if step in range(3 if version == 1 else len(TITLES)) and status in (
                    "active",
                    "complete",
                    "skipped",
                ):
                    self.step, self.status = step, status
        except (OSError, TypeError, ValueError, KeyError):
            pass

    def should_offer(self, *, existing):
        return not self.read_only and (
            self.status == "active" or (not self.status and not existing)
        )

    def save(self, step, status):
        if self.read_only or self.status in ("complete", "skipped"):
            return True
        try:
            write_ini(self.path, {"version": VERSION, "step": step, "status": status})
        except OSError:
            return False
        self.step, self.status = step, status
        return True


class Tutorial(QDialog):
    def __init__(self, panel, state):
        super().__init__(panel)
        self.panel, self.state = panel, state
        self.setWindowTitle("SPAS 使用教程")
        self.resize(620, 450)
        self.setMinimumWidth(490)
        self.setWindowIcon(panel.windowIcon())
        self.step = state.step if state.status == "active" else 0
        self.local_started = False
        self.online_started = False
        self.started_status = ""

        shell = QVBoxLayout(self)
        shell.setContentsMargins(20, 16, 20, 16)
        self.heading = label(style="section")
        self.pages = QStackedWidget()
        self.note = label(style="error")
        shell.addWidget(self.heading)
        shell.addWidget(self.pages, 1)
        shell.addWidget(self.note)
        self.prepare_game(self.add_page())
        self.prepare_library(self.add_page())
        self.ready_page(self.add_page())
        self.help_page(self.add_page())
        self.back = QPushButton("上一步", clicked=lambda: self.navigate(-1))
        self.next = QPushButton("继续", clicked=lambda: self.navigate(1))
        self.next.setObjectName("primary")
        self.skip = QPushButton("跳过教程", clicked=self.skip_tutorial)
        row(shell, self.back, self.next, self.skip)
        apply_theme(self, THEMES[panel.preferences.theme])
        self.show_step()

    @property
    def updater(self):
        return self.panel.service.updater

    def add_page(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        self.pages.addWidget(widget)
        return layout

    def sample(self, layout):
        sample = card(layout, "合成双语预览")
        sample.addWidget(label("守夜人　请把提灯留在石桥边。"))
        sample.addWidget(label("Please leave the lantern by the stone bridge.", "gold"))

    def prepare_game(self, layout):
        instructions = card(layout, "游戏内语言")
        instructions.addWidget(label("将配音设为英文，将文本设为简体中文。现在可以直接点“继续”。"))
        instructions.addWidget(
            label("SPAS 从画面识别中文字幕，再从本机台词库匹配英文。无需麦克风。", "hint")
        )
        self.sample(layout)
        layout.addStretch(1)

    def prepare_library(self, layout):
        current = card(layout, "台词库")
        self.library = label(style="gold")
        self.progress = label(style="hint")
        current.addWidget(self.library)
        current.addWidget(self.progress)
        self.acquisition = QWidget()
        setup = QVBoxLayout(self.acquisition)
        setup.setContentsMargins(0, 0, 0, 0)
        setup.addWidget(
            label("请选择你有权使用的来源。点击获取将连接 GitHub 一次，台词文件最多 64 MiB。")
        )
        setup.addWidget(label("校验和建库在本机进行。自动更新可在首页 → 台词库单独开启。", "hint"))
        setup.addWidget(label("安装程序只获取应用文件。台词需要在这里单独准备。", "hint"))
        form = QFormLayout()
        self.repository = QLineEdit(self.panel.preferences.repository)
        self.branch = QLineEdit(self.panel.preferences.branch)
        self.repository.setMaxLength(165)
        self.branch.setMaxLength(100)
        form.addRow("GitHub 仓库", self.repository)
        form.addRow("分支", self.branch)
        setup.addLayout(form)
        self.get = QPushButton("从此来源获取一次", clicked=self.get_once)
        self.get.setObjectName("primary")
        self.import_button = QPushButton("导入本地 JSON…", clicked=self.import_file)
        row(setup, self.get, self.import_button)
        current.addWidget(self.acquisition)
        self.cancel_button = QPushButton("取消当前操作", clicked=self.cancel_operation)
        updates = QPushButton("前往自动更新设置", clicked=self.open_update_settings)
        row(current, updates, self.cancel_button)
        layout.addStretch(1)

    def ready_page(self, layout):
        settings = card(layout, "开启英文字幕")
        settings.addWidget(label("选择已打开的游戏主窗口，侦探名字可留空。开启后切回游戏。"))
        form = QFormLayout()
        self.windows = QComboBox()
        self.windows.currentIndexChanged.connect(self.refresh)
        self.player = QLineEdit(self.panel.player.text())
        self.player.setMaxLength(self.panel.player.maxLength())
        self.player.setPlaceholderText("可以留空")
        form.addRow("游戏主窗口", self.windows)
        form.addRow("侦探名字", self.player)
        settings.addLayout(form)
        refresh = QPushButton("刷新窗口", clicked=self.load_windows)
        self.start = QPushButton("开启英文字幕", clicked=self.start_subtitles)
        row(settings, refresh, self.start)
        settings.addWidget(label("默认区域兼顾单双行字幕，通常无需调整。", "hint"))
        settings.addWidget(label("在「字幕样式」可预览内置字体，或导入自己的 TTF / OTF。", "hint"))
        self.sample(layout)
        layout.addStretch(1)

    def help_page(self, layout):
        keys = card(layout, "在游戏前台使用快捷键")
        self.key_labels = {action: label() for action in ACTIONS}
        self.refresh_shortcuts()
        for summary in self.key_labels.values():
            keys.addWidget(summary)
        keys.addWidget(label("修改快捷键时，点击现有绑定，按下新按键，再点「应用」。", "hint"))
        keys.addWidget(QPushButton("打开快捷键设置", clicked=self.open_shortcuts))
        feedback = card(layout, "反馈问题")
        feedback.addWidget(label("请提供 SPAS 与 Windows 版本、窗口模式、复现步骤和错误信息。"))
        feedback.addWidget(label("分享前请移除个人路径、原始配置、台词库及含隐私的截图。", "hint"))
        feedback.addWidget(QPushButton("打开 GitHub 问题反馈", clicked=self.open_feedback))
        layout.addWidget(
            label(
                "升级前请完全退出 SPAS。配置和台词库位于 %LOCALAPPDATA%\\SilverPalaceAutoSubtitle，"
                "可以在退出后备份，卸载会保留这些资料。",
                "hint",
            )
        )
        layout.addStretch(1)

    def open_shortcuts(self):
        self.panel.go(Page.KEYS)
        self.accept()

    def refresh_shortcuts(self):
        current = self.panel.preferences.shortcuts()
        for action, (_, title, _) in ACTIONS.items():
            set_text(self.key_labels[action], f"{title}：{current[action] or '未设置'}")

    @staticmethod
    def open_feedback():
        QDesktopServices.openUrl(QUrl(f"{PROJECT_URL}/issues"))

    def load_windows(self):
        choice = self.windows.currentData()
        self.panel.populate()
        self.windows.blockSignals(True)
        self.windows.clear()
        preferred = self.panel.windows.currentData()
        for i in range(self.panel.windows.count()):
            window = self.panel.windows.itemData(i)
            self.windows.addItem(self.panel.windows.itemText(i), window)
            if window and window == (choice or preferred):
                self.windows.setCurrentIndex(i)
        self.windows.blockSignals(False)
        self.refresh()

    def get_once(self):
        self.online_started = self.updater.check_once(
            self.repository.text().strip(), self.branch.text().strip()
        )
        self.started_status = self.updater.message
        self.refresh()

    def import_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "选择台词 JSON", "", "Wiki JSON (*.json)")
        if path:
            self.local_started = self.panel.service.import_file(Path(path))
            self.started_status = self.updater.message
            self.refresh()

    def cancel_operation(self):
        if self.updater.kind == "once" and self.online_started:
            self.updater.cancel_once()
        elif self.updater.kind == "import" and self.local_started:
            self.updater.cancel()
        self.refresh()

    def open_update_settings(self):
        self.panel.go(Page.LIBRARY)
        self.reject()

    def refresh(self):
        if not hasattr(self, "start"):
            return
        service, updater = self.panel.service, self.updater
        if service.has_library:
            info = service.library_info
            set_text(
                self.library,
                f"已就绪 · {info.get('texts', '—')} 条 · {info.get('wiki_version', '本地导入')}",
            )
        else:
            set_text(self.library, "此设备尚无可用台词库")
        busy = updater.job is not None
        progress = updater.phase or updater.message or self.started_status
        if updater.switching:
            progress = "已通过校验，正在切换台词库…"
        elif updater.phase == "正在下载台词文件…" and updater.progress:
            done, total = updater.progress
            progress = f"正在下载台词 · {done / 2**20:.1f} / {total / 2**20:.1f} MiB"
        set_text(self.progress, progress)
        self.progress.setVisible(bool(progress))
        self.acquisition.setVisible(not service.has_library)
        self.get.setEnabled(not busy and not updater.preferences.fixed)
        self.import_button.setEnabled(not busy)
        self.repository.setEnabled(not busy)
        self.branch.setEnabled(not busy)
        ours = (
            updater.kind == "once"
            and self.online_started
            or (updater.kind == "import" and self.local_started)
        )
        self.cancel_button.setVisible(bool(ours and busy))
        window = self.windows.currentData()
        self.start.setEnabled(
            service.has_library
            and bool(window)
            and self.panel.window_available(window.identity)
            and not service.running
            and not service.busy
        )
        if self.step == len(TITLES) - 1:
            self.refresh_shortcuts()
        self.next.setText(
            ("继续", "继续" if service.has_library else "稍后设置", "继续", "完成")[self.step]
        )

    def start_subtitles(self):
        window = self.windows.currentData()
        if not window or not self.panel.window_available(window.identity):
            self.load_windows()
            return
        for i in range(self.panel.windows.count()):
            if self.panel.windows.itemData(i) == window:
                self.panel.windows.setCurrentIndex(i)
                self.panel.player.setText(self.player.text())
                self.step = len(TITLES) - 1
                self.persist("active")
                self.panel.tutorial_home()
                self.accept()
                self.panel.primary_action()
                return

    def persist(self, status):
        text = "" if self.state.save(self.step, status) else "无法保存教程进度，下次可从首页重开。"
        set_text(self.note, text)
        self.note.setVisible(bool(text))

    def show_step(self):
        set_text(self.heading, f"{self.step + 1} / {len(TITLES)} · {TITLES[self.step]}")
        self.pages.setCurrentIndex(self.step)
        self.back.setEnabled(self.step > 0)
        self.persist("active")
        if self.step == 2:
            self.load_windows()
        self.refresh()

    def navigate(self, delta):
        if self.step == len(TITLES) - 1 and delta > 0:
            self.finish()
            return
        self.step = max(0, self.step + delta)
        self.show_step()

    def skip_tutorial(self):
        self.cancel_operation()
        if self.online_started:
            self.updater.cancel_once()
        self.finish("skipped")

    def finish(self, status="complete"):
        self.persist(status)
        self.panel.tutorial_home()
        self.accept()
