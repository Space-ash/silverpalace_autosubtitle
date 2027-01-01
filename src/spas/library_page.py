"""Dialogue library status and optional Wiki sync controls."""

from dataclasses import replace
from datetime import datetime

from PySide6.QtWidgets import QFormLayout, QLineEdit, QMessageBox, QPushButton

from .config import SCHEMA
from .database import previous_path
from .library_update import WAITING
from .panel_theme import Toggle
from .panel_widgets import card, label, row, set_text


class LibraryControls:
    def __init__(self, panel, layout):
        self.panel = panel
        self.fix_attempted = False
        current = card(layout, "当前台词库")
        panel.library = label(style="gold")
        panel.library_details = label(style="hint")
        self.remote_status = label(style="hint")
        self.activity = label(style="hint")
        self.progress = label(style="hint")
        self.pending_status = label(style="hint")
        for item in (
            panel.library,
            panel.library_details,
            self.remote_status,
            self.activity,
            self.progress,
            self.pending_status,
        ):
            current.addWidget(item)
        panel.import_button = QPushButton("导入 Wiki JSON…")
        panel.import_button.clicked.connect(panel.choose_import)
        self.rollback = QPushButton("回滚上一版…")
        self.rollback.clicked.connect(self.restore)
        row(current, panel.import_button, self.rollback)
        self.check = QPushButton("立即检查")
        self.check.setObjectName("primary")
        self.check.clicked.connect(lambda: self.request(download=False))
        self.download = QPushButton("下载并更新")
        self.download.clicked.connect(lambda: self.request(download=True))
        row(current, self.check, self.download)
        self.cancel = QPushButton("取消操作")
        self.cancel.clicked.connect(panel.service.updater.cancel)
        self.retry = QPushButton("重试切换")
        self.retry.clicked.connect(self.retry_install)
        row(current, self.cancel, self.retry)

        source = card(layout, "Wiki 数据源")
        form = QFormLayout()
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        self.repo = QLineEdit()
        self.repo.setMaxLength(165)
        self.branch = QLineEdit()
        self.branch.setMaxLength(100)
        form.addRow("GitHub 仓库", self.repo)
        form.addRow("分支", self.branch)
        source.addLayout(form)
        self.save_source = QPushButton("保存来源")
        self.save_source.clicked.connect(self.change_source)
        row(source, self.save_source)
        source.addWidget(label("首次使用为仅离线，可以导入已有的 Wiki JSON。", "hint"))
        self.toggles = {}
        for name, title in (
            ("online", "允许联网"),
            ("auto_check", "自动检查"),
            ("auto_download", "自动下载"),
            ("fixed", "固定当前版本"),
        ):
            toggle = Toggle(title)
            toggle.toggled.connect(lambda enabled, field=name: self.change(field, enabled))
            source.addWidget(toggle)
            self.toggles[name] = toggle

    def sync(self):
        prefs = self.panel.preferences
        self.repo.setText(prefs.repository)
        self.branch.setText(prefs.branch)
        for field, toggle in self.toggles.items():
            toggle.blockSignals(True)
            toggle.setChecked(getattr(prefs, field))
            toggle.blockSignals(False)
        self.refresh()

    def change(self, field, enabled):
        updater = self.panel.service.updater
        if field == "fixed" and updater.rollback_fixed.exists():
            if enabled:
                self.fix_attempted = False
                self.save_rollback_fix()
        else:
            self.panel.save_panel_preferences(**{field: enabled})
        self.sync()

    def change_source(self):
        try:
            repo = SCHEMA["repository"][1](self.repo.text().strip())
            branch = SCHEMA["branch"][1](self.branch.text().strip())
        except ValueError:
            QMessageBox.warning(
                self.panel, "数据源无效", "请输入 owner/repository 格式的 GitHub 仓库及分支名。"
            )
            return
        self.panel.save_panel_preferences(repository=repo, branch=branch)
        self.sync()

    def request(self, *, download):
        self.panel.service.updater.check(download=download)
        self.refresh()

    def restore(self):
        answer = QMessageBox.question(
            self.panel,
            "回滚台词库",
            "恢复上一个可用库，并固定该版本？",
            QMessageBox.Yes | QMessageBox.Cancel,
            QMessageBox.Cancel,
        )
        if answer == QMessageBox.Yes:
            if self.panel.service.rollback_library():
                self.fix_attempted = False
            self.sync()

    def retry_install(self):
        updater = self.panel.service.updater
        if updater.candidate_eligible(updater.pending_info):
            updater.install_failed = False
            self.panel.refresh_ui()

    def save_rollback_fix(self):
        panel = self.panel
        updater = panel.service.updater
        if not updater.rollback_fixed.exists():
            self.fix_attempted = False
            return
        if self.fix_attempted or updater.switching or updater.swap_blocked:
            return
        self.fix_attempted = True
        prefs = replace(panel.current_preferences(), fixed=True)
        if panel.config.save(prefs):
            panel.preferences = prefs
            panel.service.configure_library(prefs)
            updater.acknowledge_rollback_fix()
        else:
            updater.message = "已恢复上一版。固定设置无法保存，已暂停远端切换。请重试固定当前版本。"
        self.sync()

    def refresh(self):
        service = self.panel.service
        updater, prefs, info = service.updater, self.panel.preferences, service.library_info
        busy = updater.job is not None
        self.panel.import_button.setEnabled(not busy)
        self.rollback.setEnabled(
            not busy
            and not service.running
            and not service.busy
            and not updater.swap_blocked
            and previous_path(service.path).is_file()
        )
        self.check.setEnabled(prefs.online and not busy)
        remote = updater.remote
        selected = bool(
            remote and (remote.repository, remote.branch) == (prefs.repository, prefs.branch)
        )
        differs = selected and remote.dialogue_blob != info.get("wiki_dialogue_blob")
        self.download.setVisible(bool(differs) and prefs.online)
        self.download.setEnabled(
            prefs.online and not busy and not prefs.fixed and not updater.rollback_fixed.exists()
        )
        self.cancel.setVisible(busy and not updater.switching)
        self.retry.setVisible(
            updater.install_failed and updater.candidate_eligible(updater.pending_info)
        )
        self.toggles["auto_check"].setEnabled(prefs.online)
        self.toggles["fixed"].setEnabled(not updater.switching)
        self.toggles["auto_download"].setEnabled(
            prefs.online
            and prefs.auto_check
            and not prefs.fixed
            and not updater.rollback_fixed.exists()
        )
        if selected:
            checked = datetime.fromtimestamp(updater.last_check).strftime("%Y-%m-%d %H:%M")
            remote_text = f"远端 {remote.version} · 上次成功检查 {checked}"
        else:
            remote_text = "远端版本尚未检查"
        set_text(self.remote_status, remote_text if prefs.online else "仅离线 · " + remote_text)
        progress = ""
        if updater.progress:
            received, total = updater.progress
            progress = f"正在下载 {received / 1024**2:.1f} / {total / 1024**2:.1f} MiB"
        elif updater.switching:
            progress = "正在切换台词库…"
        pending = updater.candidate_status(running=bool(service.running or service.cleanup))
        activity = "候选台词库已验证。" if updater.message == WAITING else updater.message
        for widget, text in (
            (self.activity, activity),
            (self.progress, progress),
            (self.pending_status, pending),
        ):
            set_text(widget, text)
            widget.setVisible(bool(text))
        set_text(self.panel.library, service.library_text)
        version = info.get("wiki_version", "本地导入")
        self.panel.library_details.setVisible(bool(info))
        set_text(
            self.panel.library_details, f"{version} · {service.library_details}" if info else ""
        )
