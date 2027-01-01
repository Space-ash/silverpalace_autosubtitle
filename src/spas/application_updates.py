"""Check the public release feed and display a once-per-version announcement."""

import json
import re
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication, QDialog, QPlainTextEdit, QPushButton, QVBoxLayout

from . import DISPLAY_VERSION, PROJECT_REPOSITORY, PROJECT_URL
from .config import read_ini, write_ini
from .panel_theme import THEMES, apply_theme
from .panel_widgets import label, row

RELEASES = f"https://api.github.com/repos/{PROJECT_REPOSITORY}/releases?per_page=20"
MAX_RESPONSE = 1024 * 1024
INTERVAL_MS = 6 * 60 * 60 * 1000


def version_key(tag):
    match = re.fullmatch(
        r"v(\d{1,5})\.(\d{1,5})\.(\d{1,5})(?:-rc\.([1-9]\d{0,4}))?", tag, flags=re.ASCII
    )
    if match:
        major, minor, patch, preview = match.groups()
        return int(major), int(minor), int(patch), preview is None, int(preview or 0)
    return None


@dataclass(frozen=True)
class Release:
    tag: str
    notes: str

    @property
    def url(self):
        return f"{PROJECT_URL}/releases/tag/{self.tag}"


def newest_release(payload, current=DISPLAY_VERSION):
    installed = version_key(current)
    entries = json.loads(payload)
    if not isinstance(entries, list) or installed is None:
        raise ValueError("Invalid release feed or application version")
    selected = None
    highest = installed
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("draft") is not False:
            continue
        tag = entry.get("tag_name")
        published = entry.get("published_at")
        version = version_key(tag) if isinstance(tag, str) else None
        if not version or version <= highest or not isinstance(published, str) or not published:
            continue
        is_preview = not version[3]
        if (installed[3] and is_preview) or entry.get("prerelease") is not is_preview:
            continue
        body = entry.get("body")
        notes = body[:8000].strip() if isinstance(body, str) else ""
        selected = Release(tag, notes)
        highest = version
    return selected


class ApplicationUpdates(QObject):
    status_changed = Signal(str)

    def __init__(self, panel, path):
        super().__init__(panel)
        self.panel = panel
        self.path = path
        self.network = QNetworkAccessManager(self)
        self.timer = QTimer(self, singleShot=True)
        self.timer.timeout.connect(self.scheduled_check)
        self.reply = self.pending = self.notice = None
        self.enabled = self.started = self.manual = False
        try:
            self.seen = version_key(str(read_ini(path).get("seen", "")))
        except (OSError, ValueError):
            self.seen = None

    def start(self):
        self.started = True
        if self.enabled:
            self.timer.start(2000)

    def scheduled_check(self):
        if self.started and self.enabled:
            self.timer.start(INTERVAL_MS)
            self.check()

    def set_enabled(self, enabled):
        if self.enabled == enabled:
            return
        self.enabled = enabled
        if enabled and self.started:
            self.timer.start(2000)
        elif not enabled:
            self.timer.stop()
            if self.pending and not self.pending[1]:
                self.pending = None
            if self.reply and not self.manual:
                self.clear_request()
                self.status_changed.emit("")

    def check(self, *, manual=False):
        if not manual and not (self.started and self.enabled):
            return
        if self.reply:
            self.manual |= manual
            return
        self.manual = manual
        self.status_changed.emit("正在检查应用更新…")
        request = QNetworkRequest(QUrl(RELEASES))
        request.setRawHeader(b"Accept", b"application/vnd.github+json")
        request.setRawHeader(b"User-Agent", b"SPAS-Windows")
        request.setAttribute(
            QNetworkRequest.RedirectPolicyAttribute, QNetworkRequest.ManualRedirectPolicy
        )
        reply = self.reply = self.network.get(request)
        reply.setReadBufferSize(MAX_RESPONSE + 1)
        reply.readyRead.connect(lambda: self.limit_response(reply))
        reply.finished.connect(lambda: self.finished(reply))
        QTimer.singleShot(10000, reply, lambda: self.timeout(reply))

    @staticmethod
    def limit_response(reply):
        if reply.bytesAvailable() > MAX_RESPONSE:
            reply.abort()

    def timeout(self, reply):
        if self.reply is reply:
            reply.abort()

    def finished(self, reply):
        if self.reply is not reply:
            return
        self.reply = None
        code = reply.attribute(QNetworkRequest.HttpStatusCodeAttribute)
        succeeded = reply.error() == QNetworkReply.NoError and code == 200
        data = (
            bytes(reply.readAll()) if succeeded and reply.bytesAvailable() <= MAX_RESPONSE else b""
        )
        reply.deleteLater()
        try:
            release = newest_release(data)
        except ValueError:
            message = (
                "GitHub 暂时限制请求，请稍后重试。"
                if code in (403, 429)
                else "无法检查应用更新，请稍后重试。"
            )
            self.status_changed.emit(message)
            return
        if release is None:
            self.pending = None
            self.status_changed.emit("当前版本已是最新。")
            return
        self.status_changed.emit(f"发现新版 SPAS {release.tag}。")
        if (self.manual or self.seen is None or version_key(release.tag) > self.seen) and (
            self.pending is None or self.pending[0].tag != release.tag or self.manual
        ):
            self.pending = (release, self.manual)
        self.show_pending()

    def show_pending(self):
        if (
            not self.pending
            or self.notice is not None
            or self.panel.tutorial is not None
            or not self.panel.isVisible()
            or self.panel.isMinimized()
            or not self.panel.isActiveWindow()
            or QApplication.activeModalWidget() is not None
        ):
            return
        release, _ = self.pending
        self.pending = None
        dialog = self.notice = QDialog(self.panel)
        dialog.setAttribute(Qt.WA_DeleteOnClose)
        dialog.setWindowTitle("SPAS 更新公告")
        dialog.setWindowIcon(self.panel.windowIcon())
        dialog.resize(540, 380)
        layout = QVBoxLayout(dialog)
        layout.addWidget(label(f"SPAS {release.tag} 已发布", "title"))
        layout.addWidget(label(f"当前版本 {DISPLAY_VERSION}", "hint"))
        notes = QPlainTextEdit(readOnly=True)
        notes.setPlainText(release.notes or "此版本的详细信息见 GitHub 发布页。")
        layout.addWidget(notes)
        later = QPushButton("稍后", clicked=dialog.reject)
        details = QPushButton("打开发布页", clicked=lambda: self.open_release(dialog, release))
        details.setObjectName("primary")
        row(layout, later, details)
        dialog.finished.connect(lambda: self.dismissed(release))
        apply_theme(dialog, THEMES[self.panel.preferences.theme])
        dialog.show()

    @staticmethod
    def open_release(dialog, release):
        if QDesktopServices.openUrl(QUrl(release.url)):
            dialog.accept()

    def dismissed(self, release):
        self.notice = None
        if self.pending and self.pending[0] == release:
            self.pending = None
        if self.seen is None or version_key(release.tag) > self.seen:
            self.seen = version_key(release.tag)
            try:
                write_ini(self.path, {"seen": release.tag})
            except OSError:
                pass

    def clear_request(self):
        if self.reply:
            reply, self.reply = self.reply, None
            reply.abort()
            reply.deleteLater()

    def close(self):
        self.started = False
        self.timer.stop()
        self.clear_request()
