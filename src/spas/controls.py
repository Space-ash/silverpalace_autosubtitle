"""Win32 foreground-only hotkeys and manual capture calibration."""

import ctypes
from ctypes import wintypes
from typing import ClassVar

from PySide6.QtCore import QAbstractNativeEventFilter, QSettings
from PySide6.QtWidgets import QApplication, QComboBox, QFormLayout, QLineEdit, QSpinBox, QWidget

from .database import default_path

GENDERS = ("", "M", "F")


class Hotkeys(QAbstractNativeEventFilter):
    bindings: ClassVar = {
        1: (0, 0x77, "F8"),
        2: (0, 0x79, "F10"),
        3: (2, 0x77, "Ctrl+F8"),
        4: (6, 0x50, "Ctrl+Shift+P"),
    }

    def __init__(self, on_command):
        super().__init__()
        self.enabled = False
        self.registered = set()
        self.errors = []
        self.on_command = on_command
        QApplication.instance().installNativeEventFilter(self)

    def attach(self, enabled):
        if enabled == self.enabled:
            return
        for key in self.registered:
            ctypes.windll.user32.UnregisterHotKey(None, key)
        self.registered.clear()
        self.errors.clear()
        self.enabled = enabled
        if enabled:
            for key, (mod, vk, title) in self.bindings.items():
                if ctypes.windll.user32.RegisterHotKey(None, key, mod | 0x4000, vk):
                    self.registered.add(key)
                else:
                    self.errors.append(title)

    def nativeEventFilter(self, event_type, message):
        # Qt can deliver a thread message as windows_generic_MSG as well.
        if self.enabled and bytes(event_type) in (
            b"windows_dispatcher_MSG",
            b"windows_generic_MSG",
        ):
            msg = wintypes.MSG.from_address(int(message))
            if not msg.hWnd and msg.message == 0x0312 and msg.wParam in self.registered:
                mod, vk, _ = self.bindings[msg.wParam]
                if (msg.lParam & 0xF, (msg.lParam >> 16) & 0xFFFF) == (mod, vk):
                    self.on_command(msg.wParam)
                    return True, 0
        return False, 0

    def close(self):
        self.attach(False)
        QApplication.instance().removeNativeEventFilter(self)


class Calibration(QWidget):
    def __init__(self, settings=None):
        super().__init__()
        self.settings = (
            settings
            if settings is not None
            else QSettings(str(default_path().with_name("config.ini")), QSettings.IniFormat)
        )
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        self.width_pct = QSpinBox()
        self.width_pct.setRange(35, 98)
        self.width_pct.setValue(70)
        self.center_pct = QSpinBox()
        self.center_pct.setRange(55, 86)
        self.center_pct.setValue(84)
        self.height_pct = QSpinBox()
        self.height_pct.setRange(6, 18)
        self.height_pct.setValue(10)
        for title, box in [
            ("中文区域宽度", self.width_pct),
            ("中心高度", self.center_pct),
            ("区域高度", self.height_pct),
        ]:
            box.setSuffix("%")
            form.addRow(title, box)
        self.player = QLineEdit()
        self.player.setMaxLength(48)
        self.player.setPlaceholderText("选填，仅保存在本机")
        self.player.setText(self.settings.value("player/name", "", type=str))
        form.addRow("玩家名", self.player)
        self.gender = QComboBox()
        self.gender.addItems(["未指定", "男", "女"])
        gender = self.settings.value("player/gender", "", type=str)
        self.gender.setCurrentIndex(GENDERS.index(gender) if gender in GENDERS else 0)
        form.addRow("主角性别", self.gender)
        self.player.editingFinished.connect(self.save_player)
        self.gender.currentIndexChanged.connect(self.save_player)

    def save_player(self):
        self.settings.setValue("player/name", self.player.text().strip())
        self.settings.setValue("player/gender", GENDERS[self.gender.currentIndex()])
        self.settings.sync()

    def crop(self, client):
        return client.region(
            self.width_pct.value() / 100,
            self.height_pct.value() / 100,
            self.center_pct.value() / 100,
        )
