"""Interactive smoke test of the real panel with an in-process, synthetic Qt target."""

import os
from time import perf_counter, sleep

from PySide6.QtWidgets import QApplication

from spas.app import Panel
from spas.demo import Demo
from spas.game import foreground


def until(predicate, timeout=5):
    deadline = perf_counter() + timeout
    while perf_counter() < deadline:
        QApplication.processEvents()
        if predicate():
            return
        sleep(0.02)
    raise AssertionError("timed out waiting for " + predicate.__name__)


def run():
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    panel = Panel()
    demo = Demo()
    try:
        panel.show()
        demo.showMinimized()
        app.processEvents()
        demo.showNormal()
        demo.activateWindow()
        identity = (int(demo.winId()), os.getpid())
        print("Waiting for foreground. Select the SPAS demo window if necessary.", flush=True)

        def demo_in_foreground():
            return foreground(identity)

        until(demo_in_foreground, timeout=15)
        # The public selector deliberately excludes our own PID.
        panel.windows.addItem("fixture", identity)
        panel.windows.setCurrentIndex(panel.windows.count() - 1)
        panel.mode.setCurrentIndex(2)
        panel.start.click()

        def streaming():
            return (
                panel.overlay.isVisible()
                and panel.worker.latest.sequence >= 3
                and not panel.preview.pixmap().isNull()
            )

        until(streaming)
        first = panel.generation
        print("WGC + panel + overlay started")
        demo.showMinimized()
        until(lambda: panel.target is None)
        assert not panel.overlay.isVisible() and panel.worker.latest.image is None
        assert panel.preview.pixmap().isNull()
        print("minimize clears overlay, frame and preview")
        demo.showNormal()
        demo.activateWindow()
        until(streaming)
        assert panel.generation > first
        print("restored")
        demo.resize(1280, 720)
        until(
            lambda: panel.target and panel.target.client.w == round(1280 * demo.devicePixelRatioF())
        )
        until(streaming)
        assert panel.worker.latest.image.shape[1] == panel.target.client.chinese.w
        print("aligned after resize")
        panel.start.click()
        assert not panel.overlay.isVisible() and panel.worker.latest.image is None
        print("stop clears session")
    finally:
        panel.close()
        demo.close()


if __name__ == "__main__":
    run()
