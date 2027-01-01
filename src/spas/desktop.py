"""Notification-area controls and single-instance activation."""

from hashlib import sha256

from PySide6.QtCore import QLockFile, QObject, QThread
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QMenu, QSystemTrayIcon

from .service import Mode
from .window_icon import app_icon


class Instance(QObject):
    def __init__(self, root, activate):
        super().__init__()
        key = sha256(str(root.resolve()).casefold().encode()).hexdigest()[:24]
        self.name = "SPAS-" + key
        self.lock = QLockFile(str(root / "panel.lock"))
        self.lock.setStaleLockTime(0)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        self.server.newConnection.connect(self.receive)
        self.activate = activate
        self.owner = False

    def open(self):
        if not self.lock.tryLock(0):
            socket = QLocalSocket()
            for _ in range(8):
                socket.connectToServer(self.name)
                if socket.state() == QLocalSocket.ConnectedState or socket.waitForConnected(250):
                    socket.write(b"show\n")
                    socket.flush()
                    socket.waitForBytesWritten(250)
                    socket.disconnectFromServer()
                    break
                QThread.msleep(75)
            return False
        self.owner = True
        QLocalServer.removeServer(self.name)
        if not self.server.listen(self.name):
            self.close()
            raise RuntimeError("无法建立 SPAS 面板连接")
        return True

    def receive(self):
        while self.server.hasPendingConnections():
            socket = self.server.nextPendingConnection()
            socket.deleteLater()
            self.activate()

    def close(self):
        if self.owner:
            self.server.close()
            self.lock.unlock()
            self.owner = False


class Tray(QSystemTrayIcon):
    def __init__(self, panel):
        super().__init__(app_icon(), panel)
        self.panel = panel
        self.setToolTip("SPAS · 英文字幕")
        self.menu = QMenu(panel)
        self.open_panel = self.menu.addAction("打开面板", panel.restore_panel)
        self.power = self.menu.addAction("", panel.primary_action)
        self.pause = self.menu.addAction("", panel.pause_or_resume)
        self.hide_text = self.menu.addAction("", panel.service.toggle_subtitles)
        self.menu.addSeparator()
        self.menu.addAction("完全退出", panel.exit_program)
        self.menu.aboutToShow.connect(self.refresh)
        self.setContextMenu(self.menu)
        self.activated.connect(self.activate)

    def activate(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.panel.restore_panel()

    def refresh(self):
        service = self.panel.service
        listening = service.running and service.mode == Mode.LISTEN
        self.power.setText(
            "关闭英文字幕" if listening else "停止窗口测试" if service.running else "开启英文字幕"
        )
        self.power.setEnabled(service.running or not service.busy)
        self.pause.setText("继续" if service.paused else "暂停")
        self.pause.setVisible(listening)
        self.hide_text.setText("显示字幕" if service.hidden_text else "隐藏字幕")
        self.hide_text.setVisible(listening)
