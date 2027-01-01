import ctypes
import logging
from dataclasses import replace
from time import perf_counter
from types import SimpleNamespace
from zlib import crc32

import numpy as np
import pytest
import win32con as wc
from PySide6.QtWidgets import QApplication

from spas import overlay
from spas.geometry import Rect, Target
from spas.latency import Latency, Timing
from spas.model import Line, Match
from spas.pipeline import Result, Ticket
from spas.reading import Reading
from spas.service import Service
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
    if qt.platformName() == "offscreen":
        visible = False

        def show_frame(hwnd, after, x, y, w, h, flags):
            nonlocal visible
            if flags & wc.SWP_SHOWWINDOW:
                events.append(("show", visible))
                visible = True

        def hide_frame(*_):
            nonlocal visible
            visible = False

        monkeypatch.setattr(overlay.gui, "CreateWindowEx", lambda *_: 1)
        monkeypatch.setattr(overlay.gui, "SetWindowPos", show_frame)
        monkeypatch.setattr(overlay.gui, "ShowWindow", hide_frame)
        monkeypatch.setattr(overlay.gui, "DestroyWindow", hide_frame)
        monkeypatch.setattr(overlay.gui, "GetWindowLong", lambda *_: overlay.STYLES)
        monkeypatch.setattr(window, "isVisible", lambda: visible)
        monkeypatch.setattr(
            overlay,
            "submit_frame",
            lambda _, box, frame: events.append(("submit", visible, bytes(frame.constBits()))),
        )
        try:
            yield window, target, events
        finally:
            window.close()
        return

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
    image = overlay.render_frame(target.client.english, text, content_height=target.client.h)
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


def test_changing_subtitle_font_redraws_identical_caption_once(layer):
    window, target, events = layer
    assert window.display(target, SHORT)
    original = events[0][2]
    style = replace(target.subtitle_style, font="Cousine")
    changed = replace(target, subtitle_style=style)
    assert window.display(changed, SHORT) and not window.reused
    assert events[-1][2] != original
    assert window.display(changed, SHORT) and window.reused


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


def test_mock_layer_reuses_pixels_across_tickets_and_redraws_after_hide_or_resize(monkeypatch):
    qt = QApplication.instance() or QApplication([])
    window = overlay.Overlay()
    window.hwnd = 1
    rect = Rect(0, 0, 2560, 1440)
    target = Target(1, 2, rect, rect, rect, "test", 96)
    visible = True
    submits = []

    def show(*_):
        nonlocal visible
        visible = True

    def hide(*_):
        nonlocal visible
        visible = False

    monkeypatch.setattr(overlay.gui, "SetWindowPos", show)
    monkeypatch.setattr(overlay.gui, "ShowWindow", hide)
    monkeypatch.setattr(overlay.gui, "GetWindowLong", lambda *_: overlay.STYLES)
    monkeypatch.setattr(window, "isVisible", lambda: visible)
    monkeypatch.setattr(
        overlay,
        "submit_frame",
        lambda _, box, frame: submits.append((box, bytes(frame.constBits()))),
    )
    session = Session(target, 2, 1)
    first = Ticket(session, 1, 1, 1.0)
    second = Ticket(session, 2, 2, 1.25)
    assert window.display(target, SHORT, ticket=first)
    original = window.frame
    assert window.presentation is not None
    panel = SimpleNamespace(overlay=window, latency=Latency(), last_measured_ticket=None)
    start = perf_counter() - 0.1
    timing = Timing(start, start, start, start)
    result = Result(
        first, Reading("测试", 1), Match("测试", 100, Line("1", "测试", SHORT)), 0, 0, timing
    )
    Service.record_display(panel, result, start, start)
    assert len(panel.latency.samples["shown"]) == 1
    assert window.display(target, SHORT, ticket=second)
    assert window.ticket is second and window.frame is original
    assert window.reused and window.presentation is None and len(submits) == 1
    Service.record_display(panel, replace(result, ticket=second), perf_counter(), perf_counter())
    assert len(panel.latency.samples["shown"]) == 1

    window.hide("manual_hide")
    assert window.frame is None and not visible
    assert window.display(target, SHORT, ticket=second)
    assert visible and window.presentation is not None and len(submits) == 2
    assert submits[0] == submits[1]

    smaller = replace(target, client=Rect(0, 0, 1920, 1080))
    assert window.display(smaller, SHORT, ticket=second)
    assert window.presentation is not None and len(submits) == 3
    assert submits[-1] == (smaller.client.english, pixels(smaller, SHORT))
    assert window.display(replace(smaller, dpi=144), SHORT, ticket=second)
    assert window.presentation is not None and len(submits) == 4
    moved_box = replace(smaller.client.english, y=785)
    assert window.display(replace(smaller, dpi=144, english_roi=moved_box), SHORT, ticket=second)
    assert submits[-1][0] == moved_box and len(submits) == 5
    overlapping = replace(smaller.client.english, y=850)
    assert window.display(replace(smaller, english_roi=overlapping), SHORT, ticket=second)
    assert submits[-1][0] == smaller.client.safe_english(overlapping, smaller.chinese, adjust=True)
    qt.processEvents()
