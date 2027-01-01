"""Save release tutorial figures from an isolated Qt offscreen fixture."""

import os
from pathlib import Path

from offline_rc1_runner import guard
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication
from test_library_update import Source, finish

from spas import app
from spas.config import Config
from spas.game import Window
from spas.panel_widgets import Page


def main():
    group = guard()
    destination = Path(__file__).resolve().parents[1] / "docs" / "images"
    destination.mkdir(exist_ok=True)
    qt = QApplication([])
    assert qt.platformName() == "offscreen"
    qt.setQuitOnLastWindowClosed(False)
    qt.setStyle("Fusion")
    fonts = Path(os.environ["SystemRoot"]) / "Fonts"
    for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf"):
        assert QFontDatabase.addApplicationFont(str(fonts / name)) >= 0
    qt.setFont(QFont("Microsoft YaHei UI", 10))
    window = Window("synthetic.exe", "合成示例窗口", (101, 102))
    app.list_windows = lambda: [window]
    app.window_exists = lambda identity: identity == window.identity
    panel = app.Panel(Config(group / "local" / "guide.ini"), enable_tray=False)
    panel.resize(920, 690)
    panel.show()

    def capture(widget, name):
        qt.processEvents()
        raster = widget.grab()
        assert not raster.isNull() and raster.save(str(destination / name), "PNG")
        print(name, raster.width(), raster.height())

    try:
        panel.show_tutorial()
        tutorial = panel.tutorial
        capture(tutorial, "tutorial-game.png")
        tutorial.navigate(1)
        capture(tutorial, "tutorial-library.png")
        source = Source()
        library = group / "合成台词.json"
        library.write_bytes(source.data)
        updater = panel.service.updater
        assert panel.service.import_file(library)
        finish(updater)
        panel.refresh_ui()
        panel.service.reload_library()
        panel.windows.setCurrentIndex(1)
        tutorial.navigate(1)
        capture(tutorial, "tutorial-start.png")
        tutorial.navigate(1)
        capture(tutorial, "tutorial-shortcuts.png")
        tutorial.reject()
        panel.go(Page.HOME)
        capture(panel, "home.png")
        panel.go(Page.APPEARANCE)
        capture(panel, "appearance.png")
        panel.go(Page.LIBRARY)
        capture(panel, "library.png")
    finally:
        panel.exit_program()
        qt.processEvents()


if __name__ == "__main__":
    main()
