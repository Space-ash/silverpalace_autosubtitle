from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication, QWidget
from win32con import VK_LBUTTON, VK_SPACE

from spas import advance_input
from spas.geometry import Rect, Target
from spas.worker import Session, Worker


def test_input_sampler_counts_only_foreground_press_edges(monkeypatch):
    qt = QApplication.instance() or QApplication([])
    window = QWidget()
    allowed = False
    accepted = []
    reads = []
    state = {}
    control = advance_input.AdvanceInput(window, lambda: allowed, accepted.append)

    def key_state(key):
        reads.append(key)
        return state.get(key, 0)

    monkeypatch.setattr(advance_input.win32api, "GetAsyncKeyState", key_state)
    try:
        control.attach(True)
        assert control.timer.isActive() and not reads
        state[VK_LBUTTON] = -32768
        allowed = True
        control.timer.timeout.emit()  # baseline: this mouse button was already down
        assert control.samples == 1 and not accepted
        state = {VK_LBUTTON: 1}  # ignore the shared low-order bit
        control.timer.timeout.emit()
        assert not accepted
        state = {VK_LBUTTON: -32768, ord("X"): -32768}
        control.timer.timeout.emit()
        control.timer.timeout.emit()  # holding the button does not repeat
        assert len(accepted) == 1
        state[VK_SPACE] = -32768
        control.timer.timeout.emit()
        assert len(accepted) == 2
        allowed = False
        control.timer.timeout.emit()
        state[ord("F")] = -32768
        allowed = True
        control.timer.timeout.emit()
        assert len(accepted) == 2  # no event for input carried over a focus change
        assert set(reads) == {VK_LBUTTON, VK_SPACE, ord("F")}
        control.attach(False)
        assert not control.timer.isActive()
        assert len(reads) == 3 * control.samples
    finally:
        control.attach(False)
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
