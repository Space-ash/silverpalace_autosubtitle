"""Render the four themes using a synthetic game window and local library."""

import argparse
import json
import os
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from PySide6.QtGui import QFontDatabase, QImage, QPainter
from PySide6.QtWidgets import QApplication
from test_database import fixture

from spas import app
from spas.config import Config
from spas.database import build, default_path
from spas.game import Window
from spas.panel_theme import THEMES
from spas.panel_widgets import Page


def render(destination):
    destination.mkdir(parents=True, exist_ok=True)
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    qt = QApplication([])
    fonts = Path(os.environ["SystemRoot"]) / "Fonts"
    for filename in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf"):
        if (fonts / filename).is_file():
            QFontDatabase.addApplicationFont(str(fonts / filename))
    assert "Microsoft YaHei UI" in QFontDatabase.families()
    window = Window("sample.exe", "白银之城 · 示例游戏窗口", (1, 2))
    app.list_windows = lambda: [window]
    app.window_exists = lambda identity: identity == window.identity
    with TemporaryDirectory(prefix="SPAS preview ") as data:
        os.environ["LOCALAPPDATA"] = data
        source = Path(data) / "demo.json"
        source.write_text(json.dumps(fixture()), encoding="utf-8")
        build(source, default_path())
        config = Config()
        for theme in THEMES:
            assert config.save(
                replace(
                    config.saved,
                    theme=theme,
                    process=window.process,
                    predict=True,
                    width=920,
                    height=700,
                )
            )
            panel = app.Panel(config, enable_tray=False)
            panel.resize(920, 700)
            panel.recent_zh.setText("下一班渡船快到了。")
            panel.recent_en.setText("The next ferry is almost here.")
            panel.show()
            qt.processEvents()
            home = panel.grab().toImage()
            panel.go(Page.PREFERENCES)
            qt.processEvents()
            preferences = panel.grab().toImage()
            panel.go(Page.LIBRARY)
            qt.processEvents()
            # Show on and off toggles in the previews across the example states.
            library = panel.grab().toImage()
            image = QImage(home.width() * 2, home.height(), QImage.Format_RGB32)
            painter = QPainter(image)
            painter.drawImage(0, 0, home)
            painter.drawImage(
                home.width(), 0, preferences if theme in ("gold", "pine") else library
            )
            painter.end()
            assert image.save(str(destination / f"spas-{theme}.png"))
            panel.exit_program()
    qt.quit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    render(parser.parse_args().destination)
