import json
from dataclasses import replace

import pytest
from PIL import Image
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QApplication

from spas import app
from spas.config import Config
from spas.desktop import Instance
from spas.diagnostic_report import export
from spas.game import Window
from spas.geometry import Rect, Target
from spas.latency import Latency
from spas.panel_theme import Backdrop, read_background, save_background
from spas.panel_widgets import Page
from spas.pipeline import Ticket
from spas.shortcuts import Action
from spas.timeline import LIMIT
from spas.worker import Session


def test_single_instance_wakes_owner_without_obtaining_lock(tmp_path):
    qt = QApplication.instance() or QApplication([])
    opened = []
    primary = Instance(tmp_path, lambda: opened.append(1))
    secondary = Instance(tmp_path, lambda: opened.append(2))
    try:
        assert primary.open()
        assert not secondary.open()
        qt.processEvents()
        assert opened == [1]
    finally:
        primary.close()
        secondary.close()


def test_v2_background_save_and_missing_fallback(tmp_path):
    path = tmp_path / "config.ini"
    path.write_text("[General]\nversion=2\n[player]\nname=Test\n[hotkeys]\npause=F7\n")
    config = Config(path)
    assert config.saved.name == "Test" and config.saved.pause_key == "F7"
    assert (next(tmp_path.glob("config.previous-*"))).read_text() == (
        "[General]\nversion=2\n[player]\nname=Test\n[hotkeys]\npause=F7\n"
    )
    source = tmp_path / "用户原图.webp"
    Image.new("RGB", (64, 36), "#49637a").save(source)
    original = source.read_bytes()
    asset = save_background(tmp_path, read_background(source))
    assert source.read_bytes() == original
    assert config.save(replace(config.saved, theme="mist", background_asset=asset.name))
    backdrop = Backdrop(tmp_path)
    backdrop.load(Config(path).saved.background_asset)
    assert not backdrop.image.isNull() and not backdrop.missing
    asset.write_bytes(b"damaged")
    backdrop.load(asset.name, force=True)
    assert backdrop.image.isNull() and backdrop.missing


def test_timeline_bounded_and_export_has_no_personal_identifiers(tmp_path):
    latency = Latency()
    bounds = Rect(0, 0, 1280, 720)
    session = Session(Target(456, 789, bounds, bounds, bounds, "C:/Sensitive/device", 96), 0, 1)
    ticket = Ticket(session, 7, 8, 1, stream=4)
    for _ in range(LIMIT + 20):
        latency.event("outline", ticket=ticket, reason="private path")
    latency.subtitle_presented("Private dialogue", "secret dialogue id", ticket, 2)
    latency.subtitle_presented("", None, None, 2.1)
    latency.subtitle_presented("Private dialogue", "secret dialogue id", ticket, 2.2)
    output = tmp_path / "report.json"
    export(output, latency)
    raw = output.read_text(encoding="utf-8")
    assert all(
        word not in raw
        for word in (
            "Private dialogue",
            "secret dialogue id",
            "Sensitive",
            "private path",
            "hwnd",
            "pid",
        )
    )
    result = json.loads(raw)
    assert len(result["events"]) == LIMIT
    restored = next(item for item in result["events"] if item["kind"] == "restore")
    assert restored["session"] == 1 and restored["generation"] == 7 and restored["frame"] == 8
    assert restored["caption"] == 1 and restored["duration_ms"] == 100
    ordinary = Latency(detailed=False)
    ordinary.subtitle_presented("Private dialogue", "secret dialogue id", ticket, 2)
    assert ordinary.timeline is None and not ordinary.samples


@pytest.mark.parametrize("size", [(560, 380), (920, 700)])
def test_theme_layouts_at_panel_sizes(tmp_path, monkeypatch, size):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "localdata"))
    qt = QApplication.instance() or QApplication([])
    game = Window("fixture.exe", "很长的示例游戏窗口" * 12, (1, 2))
    monkeypatch.setattr(app, "list_windows", lambda: [game])
    monkeypatch.setattr(app, "window_exists", lambda identity: identity == game.identity)
    config = Config(tmp_path / "config.ini")
    config.save(replace(config.saved, process=game.process))
    panel = app.Panel(config, enable_tray=False)
    try:
        panel.resize(*size)
        panel.show()
        qt.processEvents()
        home = panel.page_widgets[Page.HOME]
        for theme in ("gold", "mist", "pine", "warm"):
            assert panel.save_panel_preferences(theme=theme)
            assert not panel.grab().isNull()
            assert panel.windows.currentText() == game.title
            assert panel.start.mapTo(home.viewport(), QPoint()).y() < home.viewport().height()
            assert home.horizontalScrollBar().maximum() == 0
        if size[0] == 920:
            assert panel.player.mapTo(home.viewport(), QPoint()).y() < home.viewport().height()
        panel.go(Page.KEYS)
        panel.keys.edit(Action.HIDE, "Ctrl+Shift+P")
        assert not panel.keys.save.isEnabled()
        assert "重复" in panel.keys.status.text()
        panel.go(Page.PREFERENCES)
        assert panel.service.has_library is False
    finally:
        panel.exit_program()
