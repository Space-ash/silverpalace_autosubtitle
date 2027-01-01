import ctypes as ct
import os
from ctypes import wintypes as wt
from dataclasses import dataclass

import psutil
import pywintypes
import win32api
import win32gui as gui
import win32process

from .geometry import Rect, Target


@dataclass(frozen=True)
class Window:
    process: str
    title: str
    identity: tuple[int, int]


def list_windows():
    items = []

    def collect(hwnd, _):
        if not gui.IsWindowVisible(hwnd) or not gui.GetWindowTextLength(hwnd):
            return
        try:
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            if pid != os.getpid():
                exe = psutil.Process(pid).name()
                items.append(Window(exe, gui.GetWindowText(hwnd)[:65], (hwnd, pid)))
        except (psutil.Error, pywintypes.error):
            pass

    gui.EnumWindows(collect, None)
    return items


def window_exists(identity):
    if identity is None:
        return False
    hwnd, pid = identity
    try:
        return gui.IsWindow(hwnd) and win32process.GetWindowThreadProcessId(hwnd)[1] == pid
    except (OSError, pywintypes.error):
        return False


def client_rect(identity):
    if not window_exists(identity):
        return None
    try:
        hwnd, _ = identity
        _, _, w, h = gui.GetClientRect(hwnd)
        if w >= 200 and h >= 150 and not gui.IsIconic(hwnd):
            return Rect(*gui.ClientToScreen(hwnd, (0, 0)), w, h)
    except (OSError, pywintypes.error):
        pass
    return None


def foreground(identity):
    if not identity:
        return None
    hwnd, pid = identity
    try:
        if (
            gui.GetForegroundWindow() != hwnd
            or gui.IsIconic(hwnd)
            or not gui.IsWindowVisible(hwnd)
            or win32process.GetWindowThreadProcessId(hwnd)[1] != pid
        ):
            return None
        _, _, w, h = gui.GetClientRect(hwnd)
        if w < 200 or h < 150:
            return None
        client = Rect(*gui.ClientToScreen(hwnd, (0, 0)), w, h)
        frame = wt.RECT()
        if ct.windll.dwmapi.DwmGetWindowAttribute(
            wt.HWND(hwnd), 9, ct.byref(frame), ct.sizeof(frame)
        ):
            bounds = Rect.edges(*gui.GetWindowRect(hwnd))
        else:
            bounds = Rect.edges(frame.left, frame.top, frame.right, frame.bottom)
        info = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, 2))
        return Target(
            hwnd,
            pid,
            client,
            bounds,
            Rect.edges(*info["Monitor"]),
            info["Device"],
            ct.windll.user32.GetDpiForWindow(wt.HWND(hwnd)),
        )
    except (OSError, pywintypes.error):
        return None
