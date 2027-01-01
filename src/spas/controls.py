"""Register selected hotkeys on the GUI thread and dispatch WM_HOTKEY."""

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

from PySide6.QtCore import QAbstractNativeEventFilter
from PySide6.QtWidgets import QApplication

from .shortcuts import ACTIONS, Action, native_binding

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.RegisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT)
user32.RegisterHotKey.restype = wintypes.BOOL
user32.UnregisterHotKey.argtypes = (wintypes.HWND, ctypes.c_int)
user32.UnregisterHotKey.restype = wintypes.BOOL
WM_HOTKEY = 0x0312
MOD_NOREPEAT = 0x4000


@dataclass(frozen=True)
class RegistrationError:
    action: Action
    combination: str
    code: int

    def __str__(self):
        detail = {1409: "系统快捷键冲突", 87: "按键参数无效"}.get(self.code, "注册失败")
        return f"{self.combination} · {detail}（Win32 {self.code}）"


class Hotkeys(QAbstractNativeEventFilter):
    def __init__(self, on_command):
        super().__init__()
        self.enabled = False
        self.registered = set()
        self.errors = []
        self.on_command = on_command
        self.bindings = {action: title for action, (_, _, title) in ACTIONS.items()}
        QApplication.instance().installNativeEventFilter(self)

    def attach(self, enabled):
        if enabled == self.enabled:
            return
        for action in self.registered:
            user32.UnregisterHotKey(None, action)
        self.registered.clear()
        self.errors.clear()
        self.enabled = enabled
        if enabled:
            for action, title in self.bindings.items():
                if not title:
                    continue
                mod, vk = native_binding(title)
                ctypes.set_last_error(0)
                if user32.RegisterHotKey(None, action, mod | MOD_NOREPEAT, vk):
                    self.registered.add(action)
                else:
                    self.errors.append(RegistrationError(action, title, ctypes.get_last_error()))

    def configure(self, bindings, *, keep_active=False):
        """Probe proposed bindings and restore the previous set if any registration fails."""
        previous, enabled = self.bindings, self.enabled
        self.attach(False)
        self.bindings = dict(bindings)
        self.attach(True)
        errors = tuple(self.errors)
        if errors or not keep_active:
            self.attach(False)
        if errors:
            self.bindings = previous
            self.attach(enabled)
        return errors

    def nativeEventFilter(self, event_type, message):
        if self.enabled and bytes(event_type) in (
            b"windows_dispatcher_MSG",
            b"windows_generic_MSG",
        ):
            msg = wintypes.MSG.from_address(int(message))
            if not msg.hWnd and msg.message == WM_HOTKEY and msg.wParam in self.registered:
                action = Action(msg.wParam)
                mod, vk = native_binding(self.bindings[action])
                if (msg.lParam & 0xF, (msg.lParam >> 16) & 0xFFFF) == (mod, vk):
                    self.on_command(action)
                    return True, 0
        return False, 0

    def close(self):
        self.attach(False)
        QApplication.instance().removeNativeEventFilter(self)
