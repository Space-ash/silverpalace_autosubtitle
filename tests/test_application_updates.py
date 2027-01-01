"""Release selection and announcements with an offline Qt network fixture."""

import json
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import QApplication, QPlainTextEdit, QWidget

from spas.application_updates import MAX_RESPONSE, RELEASES, ApplicationUpdates, newest_release
from spas.config import read_ini


def entry(tag, *, preview=False, draft=False, body="修复应用启动。"):
    return {
        "tag_name": tag,
        "draft": draft,
        "prerelease": preview,
        "published_at": "2026-12-28T00:00:00Z",
        "body": body,
        "html_url": "https://example.invalid/untrusted",
    }


def feed(*entries):
    return json.dumps(entries).encode()


class Reply(QObject):
    readyRead = Signal()
    finished = Signal()

    def __init__(self):
        super().__init__()
        self.status = 200
        self.data = b""
        self.network_error = QNetworkReply.NoError

    def setReadBufferSize(self, size):
        self.buffer_size = size

    def bytesAvailable(self):
        return len(self.data)

    def readAll(self):
        return self.data

    def attribute(self, attribute):
        assert attribute == QNetworkRequest.HttpStatusCodeAttribute
        return self.status

    def error(self):
        return self.network_error

    def abort(self):
        self.network_error = QNetworkReply.OperationCanceledError
        self.finished.emit()

    def finish(self, data, status=200):
        self.status, self.data = status, data
        self.readyRead.emit()
        if self.network_error == QNetworkReply.NoError:
            self.finished.emit()


class Network:
    def __init__(self):
        self.requests = []

    def get(self, request):
        assert request.url().toString() == RELEASES
        assert (
            request.attribute(QNetworkRequest.RedirectPolicyAttribute)
            == QNetworkRequest.ManualRedirectPolicy
        )
        reply = Reply()
        self.requests.append(reply)
        return reply


@pytest.fixture
def update_controller(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    assert qt.platformName() == "offscreen"
    panel = QWidget()
    panel.tutorial = None
    panel.preferences = SimpleNamespace(theme="gold")
    monkeypatch.setattr(panel, "isActiveWindow", lambda: True)
    controller = ApplicationUpdates(panel, tmp_path / "notices.ini")
    controller.network = Network()
    messages = []
    controller.status_changed.connect(messages.append)
    panel.show()
    yield controller, panel, messages
    if controller.notice:
        controller.notice.reject()
    controller.close()
    panel.close()
    qt.processEvents()


def test_newest_release_checks_publication_channel_and_semantic_order():
    payload = feed(
        entry("v0.2.0"),
        entry("v0.3.0-rc.10", preview=True),
        entry("v0.3.0-rc.9", preview=True),
        entry("v9.0.0", draft=True),
        entry("v1.0.0-rc.1"),
        entry("v0.2.0-rc.3", preview=True),
        {**entry("v8.0.0"), "published_at": None},
    )
    assert newest_release(payload, "v0.2.0-rc.4").tag == "v0.3.0-rc.10"
    assert newest_release(payload, "v0.1.0").tag == "v0.2.0"
    assert newest_release(payload, "v0.2.0") is None
    with pytest.raises(ValueError):
        newest_release(b'{"message":"unavailable"}')


def test_announcement_waits_for_tutorial_and_dismissal_survives_restart(update_controller):
    controller, panel, _ = update_controller
    assert not controller.network.requests
    controller.set_enabled(True)
    controller.start()
    panel.tutorial = object()
    controller.check()
    release = feed(entry("v0.2.0", body='<img src="https://example.invalid/image">'))
    controller.network.requests[-1].finish(release)
    assert controller.notice is None and controller.pending
    panel.tutorial = None
    controller.show_pending()
    assert controller.notice.isVisible()
    notes = controller.notice.findChild(QPlainTextEdit)
    assert notes.toPlainText() == '<img src="https://example.invalid/image">'
    assert controller.pending is None
    controller.notice.reject()
    assert read_ini(controller.path)["seen"] == "v0.2.0"

    reopened = ApplicationUpdates(panel, controller.path)
    reopened.network = controller.network
    reopened.set_enabled(True)
    reopened.start()
    try:
        reopened.check()
        reopened.network.requests[-1].finish(release)
        assert None is reopened.notice is reopened.pending
        reopened.check(manual=True)
        reopened.network.requests[-1].finish(release)
        assert reopened.notice.isVisible()
        reopened.notice.reject()
    finally:
        reopened.close()


def test_update_offline_and_oversize_are_nonblocking_and_disabling_cancels(update_controller):
    controller, _, messages = update_controller
    controller.start()
    controller.check()
    assert not controller.network.requests
    controller.check(manual=True)
    controller.network.requests[-1].finish(b"rate limit", status=429)
    assert "限制请求" in messages[-1] and controller.notice is None
    controller.check(manual=True)
    controller.network.requests[-1].finish(b" " * (MAX_RESPONSE + 1))
    assert "无法检查" in messages[-1] and controller.reply is None
    controller.set_enabled(True)
    controller.check()
    reply = controller.reply
    controller.set_enabled(False)
    assert controller.reply is None and reply.error() == QNetworkReply.OperationCanceledError


def test_release_url_uses_project_and_validated_tag(update_controller, monkeypatch):
    controller, _, _ = update_controller
    opened = []

    def open_url(url):
        opened.append(url.toString())
        return True

    monkeypatch.setattr("spas.application_updates.QDesktopServices.openUrl", open_url)
    controller.check(manual=True)
    controller.network.requests[-1].finish(feed(entry("v0.2.0")))
    from PySide6.QtWidgets import QPushButton

    details = next(
        button
        for button in controller.notice.findChildren(QPushButton)
        if button.text() == "打开发布页"
    )
    details.click()
    assert opened == ["https://github.com/Space-ash/silverpalace_autosubtitle/releases/tag/v0.2.0"]
