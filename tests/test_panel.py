from PySide6.QtWidgets import QApplication

from spas import app
from spas.geometry import Rect, Target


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
