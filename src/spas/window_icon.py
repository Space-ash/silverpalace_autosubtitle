"""Use one artwork source for Qt and both native main-window icons."""

import ctypes
import logging
from ctypes import wintypes
from functools import lru_cache

import win32con as wc
import win32gui as gui
from PySide6.QtGui import QIcon

from .config import RESOURCES

APP_ID = "SilverPalaceAutoSubtitle.SPAS"
ICON_PATH = RESOURCES / "spas.ico"
USER32 = ctypes.windll.user32
USER32.GetDpiForWindow.argtypes = (wintypes.HWND,)
USER32.GetDpiForWindow.restype = wintypes.UINT
ICON_SIZES = (16, 20, 24, 32, 48, 64, 128, 256)


def set_app_id():
    call = ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID
    call.argtypes = (ctypes.c_wchar_p,)
    call.restype = ctypes.c_long
    result = call(APP_ID)
    if result < 0:
        logging.getLogger(__name__).warning("AppUserModelID HRESULT 0x%08x", result & 0xFFFFFFFF)
    return result


@lru_cache(maxsize=1)
def app_icon():
    return QIcon(str(ICON_PATH))


class WindowIcon:
    def __init__(self):
        self.key = None
        self.icons = ()

    def apply(self, hwnd):
        dpi = USER32.GetDpiForWindow(hwnd) or 96
        key = hwnd, dpi
        if key == self.key and self.handles(hwnd)[:2] == self.icons:
            return True
        new = []
        try:
            for metric in (wc.SM_CXSMICON, wc.SM_CXICON):
                size = USER32.GetSystemMetricsForDpi(metric, dpi)
                new.append(
                    gui.LoadImage(0, str(ICON_PATH), wc.IMAGE_ICON, size, size, wc.LR_LOADFROMFILE)
                )
        except gui.error:
            for icon in new:
                gui.DestroyIcon(icon)
            logging.getLogger(__name__).warning("Native window icon loading failed")
            return False
        self.clear()
        for kind, icon in enumerate(new):
            gui.SendMessage(hwnd, wc.WM_SETICON, kind, icon)
        self.key, self.icons = key, tuple(new)
        return self.handles(hwnd)[:2] == self.icons

    @staticmethod
    def handles(hwnd):
        small, large = (gui.SendMessage(hwnd, wc.WM_GETICON, kind, 0) for kind in (0, 1))
        return (
            small,
            large,
            gui.GetClassLong(hwnd, wc.GCL_HICONSM),
            gui.GetClassLong(hwnd, wc.GCL_HICON),
        )

    def clear(self):
        if not self.key:
            return
        hwnd, _ = self.key
        for kind, icon in enumerate(self.icons):
            if gui.IsWindow(hwnd) and gui.SendMessage(hwnd, wc.WM_GETICON, kind, 0) == icon:
                gui.SendMessage(hwnd, wc.WM_SETICON, kind, 0)
            gui.DestroyIcon(icon)
        self.key, self.icons = None, ()
