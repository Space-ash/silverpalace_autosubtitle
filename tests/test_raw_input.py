import ctypes
from dataclasses import replace

import pytest
import win32gui as gui
from PySide6.QtWidgets import QApplication, QWidget

from spas import raw_input
from spas.geometry import Rect, Target
from spas.worker import Session, Worker


@pytest.mark.parametrize("queued", [False, True])
def test_raw_input_registration_and_filters(monkeypatch, queued):
    qt = QApplication.instance() or QApplication([])

    class Window(QWidget):
        def nativeEvent(self, event_type, message):
            if bytes(event_type) == b"windows_generic_MSG":
                control.handle(message)
            return super().nativeEvent(event_type, message)

    window = Window()
    allowed = False
    accepted = []
    events = []
    control = raw_input.AdvanceInput(window, lambda: allowed, accepted.append)
    frame = raw_input.Packet()

    def read(_, __, destination, length, header_size):
        assert header_size == ctypes.sizeof(raw_input.Header)
        ctypes.memmove(destination, ctypes.byref(frame), ctypes.sizeof(frame))
        events.append(length)
        return ctypes.sizeof(frame)

    def send(kind, code, flags):
        frame.header.kind = kind
        if kind == 1:
            frame.payload.keyboard.key = code
            frame.payload.keyboard.flags = flags
        else:
            frame.payload.mouse.button_flags = flags
        if queued:
            gui.PostMessage(hwnd, raw_input.WM_INPUT, 1, 0)
            qt.processEvents()
        else:
            gui.SendMessage(hwnd, raw_input.WM_INPUT, 1, 0)

    monkeypatch.setattr(raw_input, "get_data", read)
    try:
        control.attach(True)
        assert control.enabled and control.error is None
        hwnd = control.hwnd
        send(1, 0x20, 0)  # window isn't eligible yet
        assert not events
        allowed = True
        send(1, 0x41, 0)
        send(0, 0, 0x0004)  # right button
        assert not accepted
        send(1, 0x20, 0)
        send(1, 0x20, 0)  # typematic
        send(1, 0x20, 1)
        send(1, 0x20, 0)
        send(1, 0x46, 0)
        send(0, 0, 1)
        assert len(accepted) == 4
        control.attach(False)
        send(1, 0x46, 0)
        assert not control.enabled and len(accepted) == 4
    finally:
        control.close()
        window.close()
        qt.processEvents()


def test_short_burst_is_coalesced_and_cleared_on_session_change():
    rect = Rect(0, 0, 2560, 1440)
    session = Session(Target(1, 2, rect, rect, rect, "fixture", 96), 2, 1, True)
    worker = Worker()
    worker.select(session)
    worker.advance(session, 1.0)
    assert (worker.burst, worker.burst_until) == (1, 1.5)
    for timestamp in (1.01, 1.25, 1.55):
        worker.advance(session, timestamp)
    assert (worker.burst, worker.burst_until) == (1, 1.5)
    assert worker.input_at == pytest.approx(1.55)
    worker.advance(session, 1.61)
    assert worker.burst == 2 and worker.burst_until == pytest.approx(2.11)
    current = replace(session, generation=2, low_latency=False)
    worker.select(current)
    worker.advance(session, 2.5)
    assert worker.input_at is None
    worker.advance(current, 2.6)
    assert worker.burst_until == 0 and worker.input_at == 2.6
