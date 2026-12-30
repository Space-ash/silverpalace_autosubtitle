from ctypes import windll
from types import SimpleNamespace

import numpy as np
from PySide6.QtWidgets import QApplication

from spas import app
from spas.geometry import Rect, Target
from spas.model import Line, Match
from spas.pipeline import Result, State, Ticket
from spas.reading import Reading
from spas.worker import Session, Snapshot


def test_panel_modes_and_restore(monkeypatch):
    qt = QApplication.instance() or QApplication([])
    rect = Rect(0, 0, 1280, 720)
    target = Target(101, 102, rect, rect, rect, "test", 96)
    monkeypatch.setattr(app, "list_windows", lambda: [("fixture", (101, 102))])
    monkeypatch.setattr(app, "foreground", lambda _: target)
    monkeypatch.setattr(app.win32gui, "IsWindow", lambda _: True)
    panel = app.Panel()
    try:
        panel.timer.stop()
        panel.worker.shutdown()
        panel.mode.setCurrentIndex(0)
        calls = []
        monkeypatch.setattr(panel.overlay, "display", lambda t, s: calls.append(t) or True)
        panel.start.click()
        assert not panel.running
        panel.windows.setCurrentIndex(1)
        panel.start.click()
        assert panel.running and calls == [target]
        assert panel.worker.latest.session is None
        panel.start.click()
        panel.mode.setCurrentIndex(1)
        panel.start.click()
        assert panel.worker.latest.session.target == target
        assert calls == [target]
        panel.start.click()
        panel.mode.setCurrentIndex(2)
        panel.backend.setCurrentIndex(2)
        panel.start.click()
        previous = panel.worker.latest.session
        assert previous.backend == 2 and len(calls) == 2
        monkeypatch.setattr(app, "foreground", lambda _: None)
        panel.tick()
        assert panel.worker.latest.session is None and not panel.overlay.isVisible()
        monkeypatch.setattr(app, "foreground", lambda _: target)
        panel.tick()
        assert panel.worker.latest.session.generation > previous.generation
        assert len(calls) == 3
    finally:
        panel.close()
        qt.processEvents()


def test_panel_waits_for_latest_frame_before_showing_new_result(monkeypatch):
    qt = QApplication.instance() or QApplication([])
    monkeypatch.setattr(app, "list_windows", list)
    panel = app.Panel()
    try:
        panel.timer.stop()
        rect = Rect(0, 0, 2560, 1440)
        session = Session(Target(1, 2, rect, rect, rect, "demo", 96), 0, 1)
        ticket = Ticket(session, 1, 1, 1.0)
        result = Result(
            ticket,
            Reading("我们明天再见", 0.99),
            Match("精确匹配", 100, Line("demo", "我们明天再见", "See you tomorrow.")),
            20,
            1,
        )
        frame = Snapshot(session, 3, timestamp=1.2, image=np.zeros((10, 10, 3)))
        panel.listener = SimpleNamespace(
            latest=State(session, 1, "精确匹配", result, observed_at=1.1)
        )
        assert panel.dialogue(frame, panel.listener.latest, []) == ""
        panel.listener.latest = State(session, 1, "精确匹配", result, observed_at=1.2)
        assert panel.dialogue(frame, panel.listener.latest, []) == "See you tomorrow."
        assert "我们明天再见" in panel.debug.toPlainText()
        panel.listener.latest = State(session, 2, "等待文字稳定", result, observed_at=1.2)
        assert panel.dialogue(frame, panel.listener.latest, []) == ""
    finally:
        panel.listener = None
        panel.close()
        qt.processEvents()


def test_f8_native_message_pauses_and_restarts_capture(monkeypatch):
    qt = QApplication.instance() or QApplication([])
    rect = Rect(0, 0, 2560, 1440)
    target = Target(10, 11, rect, rect, rect, "fixture", 96)
    monkeypatch.setattr(app, "list_windows", lambda: [("fixture", (10, 11))])
    monkeypatch.setattr(app, "foreground", lambda _: target)
    panel = app.Panel()
    try:
        panel.timer.stop()
        panel.worker.shutdown()
        panel.windows.setCurrentIndex(1)
        panel.start.click()
        previous = panel.worker.latest.session
        assert panel.hotkeys.enabled
        panel.hotkeys.registered.update({1, 4})

        def post_hotkey(key, modifiers, vk):
            assert windll.user32.PostThreadMessageW(
                windll.kernel32.GetCurrentThreadId(), 0x0312, key, (vk << 16) | modifiers
            )
            qt.processEvents()

        post_hotkey(1, 0, 0x77)
        assert panel.paused and panel.worker.latest.session is None
        assert not panel.overlay.isVisible()
        post_hotkey(4, 6, 0x50)
        assert not panel.paused and panel.worker.latest.session.generation > previous.generation
    finally:
        monkeypatch.undo()
        panel.close()
        qt.processEvents()


def test_listening_clears_between_lines_but_hides_on_focus_pause_and_stop(monkeypatch):
    qt = QApplication.instance() or QApplication([])
    rect = Rect(0, 0, 2560, 1440)
    target = Target(15, 16, rect, rect, rect, "fixture", 96)
    monkeypatch.setattr(app, "list_windows", lambda: [("fixture", (15, 16))])
    monkeypatch.setattr(app.win32gui, "IsWindow", lambda _: True)
    current = target
    monkeypatch.setattr(app, "foreground", lambda _: current)
    panel = app.Panel()
    try:
        panel.timer.stop()
        panel.worker.shutdown()
        panel.windows.setCurrentIndex(1)
        panel.running = True
        fake_listener = SimpleNamespace(
            latest=State(), stop_event=SimpleNamespace(set=lambda: None), join=lambda: None
        )
        panel.listener = fake_listener

        def publish(line=None):
            session = panel.worker.latest.session
            image = np.zeros((10, 10, 3), dtype=np.uint8)
            if line:
                ticket = Ticket(session, 1, 1, 1.0)
                match = Match("精确匹配", 100, Line("demo", "我们明天再见", line))
                result = Result(ticket, Reading("我们明天再见", 0.99), match, 20, 1)
                fake_listener.latest = State(session, 1, "精确匹配", result, observed_at=1.2)
            else:
                fake_listener.latest = State(session, 2, "未检测到居中对白", observed_at=1.2)
            panel.worker.latest = Snapshot(session, 2, timestamp=1.2, image=image)
            panel.tick()

        panel.tick()
        publish("See you tomorrow.")
        assert panel.overlay.isVisible() and any(panel.overlay.frame.constBits())
        publish()
        assert panel.overlay.isVisible() and not any(panel.overlay.frame.constBits())
        panel.handle_hotkey(4)
        assert not panel.overlay.isVisible() and panel.worker.latest.session is None
        panel.handle_hotkey(4)
        publish("The next morning.")
        current = None
        panel.tick()
        assert not panel.overlay.isVisible()
        current = target
        panel.tick()
        publish("The ferry is here.")
        assert panel.overlay.isVisible()
        panel.toggle()
        assert not panel.overlay.isVisible() and panel.worker.latest.session is None
    finally:
        panel.listener = None
        panel.close()
        qt.processEvents()
