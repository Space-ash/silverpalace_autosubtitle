"""Observe game advance input without installing a hook or suppressing input."""

import ctypes
from ctypes import wintypes as wt
from time import perf_counter

from PySide6.QtCore import QAbstractNativeEventFilter
from PySide6.QtWidgets import QApplication

WM_INPUT = 0x00FF
RID_INPUT = 0x10000003
RIDEV_INPUTSINK = 0x00000100
RIDEV_REMOVE = 0x00000001
VK_ADVANCE = (0x20, 0x46)


class Device(ctypes.Structure):
    _fields_ = [("page", wt.USHORT), ("usage", wt.USHORT), ("flags", wt.DWORD), ("target", wt.HWND)]


class Header(ctypes.Structure):
    _fields_ = [("kind", wt.DWORD), ("size", wt.DWORD), ("device", wt.HANDLE), ("param", wt.WPARAM)]


class Keyboard(ctypes.Structure):
    _fields_ = [
        ("make_code", wt.USHORT),
        ("flags", wt.USHORT),
        ("reserved", wt.USHORT),
        ("key", wt.USHORT),
        ("message", wt.UINT),
        ("extra", wt.ULONG),
    ]


class Mouse(ctypes.Structure):
    _fields_ = [
        ("flags", wt.USHORT),
        ("padding", wt.USHORT),
        ("button_flags", wt.USHORT),
        ("button_data", wt.USHORT),
        ("raw_buttons", wt.ULONG),
        ("x", wt.LONG),
        ("y", wt.LONG),
        ("extra", wt.ULONG),
    ]


class Payload(ctypes.Union):
    _fields_ = [("mouse", Mouse), ("keyboard", Keyboard)]


class Packet(ctypes.Structure):
    _fields_ = [("header", Header), ("payload", Payload)]


user32 = ctypes.WinDLL("user32", use_last_error=True)
register_devices = user32.RegisterRawInputDevices
register_devices.argtypes = (ctypes.POINTER(Device), wt.UINT, wt.UINT)
register_devices.restype = wt.BOOL
get_data = user32.GetRawInputData
get_data.argtypes = (wt.HANDLE, wt.UINT, ctypes.POINTER(Packet), ctypes.POINTER(wt.UINT), wt.UINT)
get_data.restype = wt.UINT


class AdvanceInput(QAbstractNativeEventFilter):
    def __init__(self, window, eligible, advance):
        super().__init__()
        self.window = window
        self.eligible = eligible
        self.advance = advance
        self.requested = self.enabled = False
        self.hwnd = None
        self.error = None
        self.held = set()
        self.packet = Packet()
        QApplication.instance().installNativeEventFilter(self)

    def attach(self, enabled):
        if enabled == self.requested:
            return
        self.requested = enabled
        self.held.clear()
        if not enabled and not self.enabled:
            self.error = None
            return
        self.hwnd = int(self.window.winId()) if enabled else None
        flags = RIDEV_INPUTSINK if enabled else RIDEV_REMOVE
        devices = (Device * 2)(Device(1, 2, flags, self.hwnd), Device(1, 6, flags, self.hwnd))
        if register_devices(devices, len(devices), ctypes.sizeof(Device)):
            self.enabled, self.error = enabled, None
        else:
            self.error = ctypes.get_last_error()

    def is_advance(self, packet):
        if packet.header.kind == 0:
            return bool(packet.payload.mouse.button_flags & 0x0001)
        if packet.header.kind == 1:
            keyboard = packet.payload.keyboard
            if keyboard.key in VK_ADVANCE:
                key = (packet.header.device, keyboard.key)
                if keyboard.flags & 0x0001:
                    self.held.discard(key)
                elif key not in self.held:
                    self.held.add(key)
                    return True
        return False

    def nativeEventFilter(self, event_type, message):
        if self.requested and self.enabled and bytes(event_type) == b"windows_generic_MSG":
            msg = wt.MSG.from_address(int(message))
            if msg.message == WM_INPUT and msg.hWnd == self.hwnd and self.eligible():
                received_at = perf_counter()
                size = wt.UINT(ctypes.sizeof(self.packet))
                read = get_data(
                    msg.lParam,
                    RID_INPUT,
                    ctypes.byref(self.packet),
                    ctypes.byref(size),
                    ctypes.sizeof(Header),
                )
                if ctypes.sizeof(Header) < read <= ctypes.sizeof(self.packet) and self.is_advance(
                    self.packet
                ):
                    self.advance(received_at)
        # Let Windows and Qt perform normal WM_INPUT processing.
        return False, 0

    def close(self):
        self.attach(False)
        QApplication.instance().removeNativeEventFilter(self)
