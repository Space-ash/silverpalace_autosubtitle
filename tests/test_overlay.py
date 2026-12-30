import ctypes
import logging
from zlib import crc32

import numpy as np
import pytest
import win32con as wc
from PySide6.QtWidgets import QApplication

from spas import overlay
from spas.geometry import Rect, Target
from spas.pipeline import Ticket
from spas.worker import Session

DOUBLE = (
    "The watchman carried a brass lantern and followed the river past the last stone bridge. "
    "When he reached the eastern gate, he stopped to write down the names of every arriving ship."
)
SHORT = "The ferry has arrived."
LAST = "Leave the lantern by the rope."


@pytest.fixture
def layer(monkeypatch):
    qt = QApplication.instance() or QApplication([])
    window = overlay.Overlay()
    rect = Rect(0, 0, 2560, 1440)
    target = Target(1, 2, rect, rect, rect, "test", 96)
    events = []
    create_dib = overlay.create_dib
    submit = overlay.gui.UpdateLayeredWindow
    show = overlay.gui.SetWindowPos
    pixels_address = ctypes.c_void_p()

    def create_bitmap(dc, header, usage, address, section, offset):
        bitmap = create_dib(dc, header, usage, address, section, offset)
        pixels_address.value = ctypes.cast(address, ctypes.POINTER(ctypes.c_void_p)).contents.value
        return bitmap

    def submit_pixels(hwnd, dc, pos, size, source_dc, point, color, alpha, flags):
        submit(hwnd, dc, pos, size, source_dc, point, color, alpha, flags)
        w, h = size
        events.append(("submit", window.isVisible(), ctypes.string_at(pixels_address, w * h * 4)))

    def show_window(hwnd, after, x, y, w, h, flags):
        if flags & wc.SWP_SHOWWINDOW:
            events.append(("show", window.isVisible()))
        return show(hwnd, after, x, y, w, h, flags)

    monkeypatch.setattr(overlay, "create_dib", create_bitmap)
    monkeypatch.setattr(overlay.gui, "UpdateLayeredWindow", submit_pixels)
    monkeypatch.setattr(overlay.gui, "SetWindowPos", show_window)
    try:
        yield window, target, events
    finally:
        window.close()
        qt.processEvents()


def pixels(target, text):
    image = overlay.render_frame(target.client.english, target.dpi, text)
    return bytes(image.constBits())


def rows(target, frame):
    box = target.client.english
    alpha = np.frombuffer(frame, np.uint8).reshape(box.h, box.w, 4)[:, :, 3]
    occupied = alpha.any(axis=1)
    return np.count_nonzero(occupied & ~np.r_[False, occupied[:-1]])


def test_two_lines_clear_to_transparent_then_one_line(layer):
    window, target, events = layer
    assert window.display(target, DOUBLE)
    assert window.display(target, "")
    assert window.display(target, SHORT)
    first, show, clear, latest = events
    assert first[:2] == ("submit", False)
    assert show == ("show", False)
    assert clear[:2] == latest[:2] == ("submit", True)
    assert rows(target, first[2]) == 2
    assert not any(clear[2])
    assert rows(target, latest[2]) == 1
    assert latest[2] == pixels(target, SHORT)


def test_one_line_replaced_with_complete_two_line_frame(layer):
    window, target, events = layer
    window.display(target, SHORT)
    window.display(target, DOUBLE)
    assert rows(target, events[0][2]) == 1
    assert rows(target, events[2][2]) == 2
    assert events[2] == ("submit", True, pixels(target, DOUBLE))


def test_rapid_three_frames_and_reshow_after_true_hide(layer, caplog):
    window, target, events = layer
    caplog.set_level(logging.DEBUG, logger="spas.subtitle.overlay")
    session = Session(target, 2, 3)
    # No Qt event processing between updates. There is no queued repaint which
    # can land after C or flush the previous frame on re-show.
    for generation, line in enumerate((SHORT, DOUBLE, LAST), 1):
        window.display(target, line, ticket=Ticket(session, generation, generation * 3, 1.0))
    assert events == [
        ("submit", False, pixels(target, SHORT)),
        ("show", False),
        ("submit", True, pixels(target, DOUBLE)),
        ("submit", True, pixels(target, LAST)),
    ]
    assert f"pixels_crc32={crc32(events[-1][2]):08x}" in caplog.text
    assert "layer_submit session=3 generation=3 frame=9 visible=True" in caplog.text
    window.hide("test_pause")
    assert not window.isVisible()
    window.display(target, DOUBLE)
    assert events[-2:] == [("submit", False, pixels(target, DOUBLE)), ("show", False)]
