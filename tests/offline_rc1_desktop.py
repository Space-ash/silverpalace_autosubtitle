"""Offscreen desktop matrix, isolated reactivation and privacy checks for RC.1."""

import json
import logging
import os
import subprocess
import sys
from dataclasses import replace
from pathlib import Path
from time import perf_counter, sleep

import pytest
from offline_rc1_runner import guard
from PIL import Image
from PySide6.QtCore import QPoint
from PySide6.QtGui import QFont, QFontDatabase
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox
from test_library_update import Source, finish

from spas import app, controls, library_update, service
from spas.config import VERSION, Config, Preferences, read_ini
from spas.desktop import Instance
from spas.game import Window
from spas.geometry import Rect, Target
from spas.panel_theme import read_background, save_background
from spas.panel_widgets import Page
from spas.pipeline import Ticket
from spas.worker import Session


@pytest.fixture(scope="module")
def qt():
    instance = QApplication.instance() or QApplication([])
    assert instance.platformName() == "offscreen"
    if os.environ.get("SPAS_APPEARANCE_SHOTS"):
        system_fonts = Path(os.environ["SystemRoot"]) / "Fonts"
        for file in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf"):
            assert QFontDatabase.addApplicationFont(str(system_fonts / file)) >= 0
        instance.setFont(QFont("Microsoft YaHei UI", 10))
    return instance


@pytest.mark.parametrize("diagnostics", [False, True])
@pytest.mark.parametrize("size", [(560, 380), (920, 700), (1094, 750)])
def test_all_named_pages_at_scale(qt, tmp_path, monkeypatch, size, diagnostics):
    fixture = Window("qa-fixture.exe", "模拟长窗口标题" * 12, (101, 102))
    monkeypatch.setattr(app, "list_windows", lambda: [fixture])
    monkeypatch.setattr(app, "window_exists", lambda identity: identity == fixture.identity)
    config = Config(tmp_path / "config.ini")
    assert config.save(replace(config.saved, process=fixture.process))
    panel = app.Panel(config, diagnostics=diagnostics, enable_tray=False)
    try:
        panel.resize(*size)
        panel.show()
        qt.processEvents()
        scale = float(os.environ["QT_SCALE_FACTOR"])
        assert panel.devicePixelRatioF() == pytest.approx(scale)
        expected = {Page.HOME, Page.APPEARANCE, Page.KEYS, Page.LIBRARY, Page.PREFERENCES}
        if diagnostics:
            expected.add(Page.DIAGNOSTICS)
        assert set(panel.page_widgets) == expected
        failures = []
        for theme in ("gold", "mist", "pine", "warm"):
            assert panel.save_panel_preferences(theme=theme)
            assert panel.property("theme") == theme
            for page, scroll in panel.page_widgets.items():
                panel.go(page)
                qt.processEvents()
                scroll.verticalScrollBar().setValue(0)
                raster = panel.grab()
                assert not raster.isNull() and scroll.isVisible()
                assert raster.width() == round(panel.width() * scale)
                assert raster.height() == round(panel.height() * scale)
                if panel.size().toTuple() != size:
                    failures.append((theme, page.value, "size", panel.size().toTuple()))
                if scroll.horizontalScrollBar().maximum():
                    failures.append(
                        (theme, page.value, "horizontal", scroll.horizontalScrollBar().maximum())
                    )
                if page == Page.HOME:
                    position = panel.start.mapTo(scroll.viewport(), QPoint())
                    assert 0 <= position.y() < scroll.viewport().height()
                    assert panel.windows.currentText() == fixture.title
                if page == Page.APPEARANCE:
                    editor = panel.appearance
                    assert editor.toolbar.rect().contains(editor.save_button.geometry())
                    if size[0] >= 920:
                        assert (
                            0
                            <= editor.scene.mapTo(scroll.viewport(), QPoint()).y()
                            < scroll.viewport().height()
                        )
                        assert (
                            0
                            <= editor.controls["color"].mapTo(scroll.viewport(), QPoint()).y()
                            < scroll.viewport().height()
                        )
                    if shots := os.environ.get("SPAS_APPEARANCE_SHOTS"):
                        target = Path(shots) / f"{theme}-{size[0]}x{size[1]}-{int(diagnostics)}.png"
                        assert raster.save(str(target), "PNG")
        print(f"{scale=} {size=} {diagnostics=} {len(expected) * 4} rasters {failures=}")
        assert not failures
    finally:
        panel.exit_program()
        qt.processEvents()


def test_second_process_reactivates_and_releases_lock(qt, tmp_path):
    root = tmp_path / "QA 进程通信"
    root.mkdir()
    activations = []
    primary = Instance(root, lambda: activations.append("restore"))
    assert primary.open()
    try:
        result = subprocess.run(
            [sys.executable, __file__, "--secondary", str(root)],
            check=False,
            capture_output=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
            timeout=8,
        )
        assert result.returncode == 0, (result.stdout, result.stderr)
        assert (root / "panel.lock").is_file()
        until = perf_counter() + 3
        while not activations and perf_counter() < until:
            qt.processEvents()
            sleep(0.025)
        assert activations == ["restore"]
    finally:
        primary.close()
    assert not (root / "panel.lock").exists()
    successor = Instance(root, lambda: None)
    try:
        assert successor.open()
    finally:
        successor.close()


def test_single_instance_recovers_after_owner_abrupt_exit(qt, tmp_path):
    root = tmp_path / "QA 中断实例"
    root.mkdir()
    result = subprocess.run(
        [sys.executable, __file__, "--crash-owner", str(root)],
        check=False,
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=8,
    )
    assert result.returncode == 94, (result.stdout, result.stderr)
    assert (root / "panel.lock").is_file()
    instance = Instance(root, lambda: None)
    try:
        assert instance.open()
        qt.processEvents()
    finally:
        instance.close()
    assert not (root / "panel.lock").exists()


def test_migration_background_and_private_exports(qt, tmp_path, monkeypatch, caplog):
    player = "QA_SENTINEL_PLAYER_71493"
    caption = "QA_SENTINEL_CAPTION_71493"
    path_marker = "QA_SENTINEL_PATH_71493"
    root = tmp_path / path_marker
    root.mkdir()
    path = root / "config.ini"
    legacy = (
        f"[General]\nversion=1\n[player]\nname={player}\n[region]\n"
        "width=53\ncenter=86.5\nheight=8\n[hotkeys]\npause=F7\n"
    ).encode()
    path.write_bytes(legacy)
    config = Config(path)
    assert read_ini(path)["version"] == str(VERSION)
    assert config.saved.font == "Segoe UI"
    assert next(root.glob("config.previous-*.ini")).read_bytes() == legacy
    source = root / f"{path_marker}.png"
    Image.new("RGB", (180, 100), "#245678").save(source)
    asset = save_background(root, read_background(source))
    assert config.save(replace(config.saved, theme="pine", background_asset=asset.name))

    export = root / "settings.ini"
    config.export(export, config.saved)
    imported = Config(root / "second.ini")
    proposed = imported.prepare_import(export, imported.saved)
    assert (
        proposed.theme,
        proposed.roi_width,
        proposed.roi_center,
        proposed.roi_height,
        proposed.pause_key,
    ) == ("pine", 53, 86.5, 8, "F7")
    assert not proposed.name and not proposed.background_asset
    assert player not in export.read_text(encoding="utf-8")
    assert imported.save(proposed)

    panel = app.Panel(Config(path), diagnostics=True, enable_tray=False)
    assert panel.player.text() == player and not panel.backdrop.image.isNull()
    report = root / "diagnostics.json"
    monkeypatch.setattr(QFileDialog, "getSaveFileName", lambda *_: (str(report), "JSON"))
    bounds = Rect(0, 0, 1920, 1080)
    ticket = Ticket(
        Session(Target(101, 102, bounds, bounds, bounds, str(root), 96), 0, 1), 7, 8, 1, stream=1
    )
    log = root / "spas.log"
    handler = logging.FileHandler(log, encoding="utf-8")
    handler.setLevel(logging.WARNING)
    logger = logging.getLogger()
    logger.addHandler(handler)
    try:
        with caplog.at_level(logging.DEBUG, logger="spas.subtitle"):
            panel.service.latency.event("outline", ticket=ticket, reason=str(root))
            panel.service.latency.subtitle_presented(caption, player, ticket, 2)
            from spas import overlay

            # Trigger the normal display request trace before any native I/O.
            class StopBeforeNative(Exception):
                pass

            def stop(*_args, **_kwargs):
                raise StopBeforeNative

            with monkeypatch.context() as patch:
                patch.setattr(overlay, "render_frame", stop)
                with pytest.raises(StopBeforeNative):
                    panel.service.overlay.display(ticket.session.target, caption, ticket=ticket)
            assert caption in caplog.text
        bad = replace(config.saved, hide_key=config.saved.pause_key)
        assert not config.save(bad)
        panel.save_diagnostics()
        raw = report.read_text(encoding="utf-8")
        assert json.loads(raw)["events"]
        handler.flush()
        warnings = log.read_text(encoding="utf-8")
        assert "config save: ValueError" in warnings
        for marker in (caption, player, path_marker):
            assert marker not in warnings and marker not in raw
        asset.unlink()
        panel.backdrop.load(asset.name, force=True)
        assert panel.backdrop.missing and panel.backdrop.image.isNull()
        monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
        monkeypatch.setattr(controls.user32, "RegisterHotKey", lambda *_: True)
        monkeypatch.setattr(controls.user32, "UnregisterHotKey", lambda *_: True)
        panel.reset_preferences()
        assert Config(path).saved == Preferences()
        assert panel.player.text() == ""
    finally:
        logger.removeHandler(handler)
        handler.close()
        panel.exit_program()
        qt.processEvents()


def test_library_retry_and_rollback_fixed_through_panel(qt, tmp_path, monkeypatch):
    monkeypatch.setattr(service, "default_path", lambda: tmp_path / "dialogues.sqlite3")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    config = Config(tmp_path / "config.ini")
    assert config.save(replace(config.saved, online=True))
    panel = app.Panel(config, enable_tray=False)
    panel.show()
    panel.go(Page.LIBRARY)
    source = Source()
    updater = panel.service.updater
    updater.http_factory = source

    def wait_until(predicate):
        limit = perf_counter() + 5
        while not predicate() and perf_counter() < limit:
            panel.refresh_ui()
            qt.processEvents()
            sleep(0.025)
        assert predicate()

    def version():
        return panel.service.library_info.get("wiki_version")

    try:
        source.change(1, version="1", translation="QA alpha")
        panel.library_controls.request(download=True)
        wait_until(lambda: version() == "1")
        source.change(2, version="2", translation="QA bravo")
        panel.library_controls.request(download=True)
        finish(updater, idle=False)
        assert updater.pending.is_file()
        replace_file = library_update.os.replace

        def locked(src, dst):
            if (src, dst) == (updater.pending, updater.path):
                raise PermissionError("QA locked destination")
            return replace_file(src, dst)

        with monkeypatch.context() as patch:
            patch.setattr(library_update.os, "replace", locked)
            wait_until(lambda: updater.install_failed)
            assert version() == "1" and panel.library_controls.retry.isVisible()
        panel.library_controls.retry.click()
        wait_until(lambda: version() == "2")
        panel.library_controls.rollback.click()
        wait_until(lambda: version() == "1")
        assert Config(config.path).saved.fixed and updater.preferences.fixed
        assert not updater.check(download=True)
    finally:
        panel.exit_program()
        qt.processEvents()
    restarted = app.Panel(Config(config.path), enable_tray=False)
    try:
        assert restarted.service.library_info["wiki_version"] == "1"
        assert restarted.service.updater.preferences.fixed
    finally:
        restarted.exit_program()
        qt.processEvents()


if __name__ == "__main__":
    group = guard()
    assert sys.argv[1] in ("--secondary", "--crash-owner")
    root = Path(sys.argv[2]).resolve(strict=True)
    assert root.is_relative_to(group / "pytest")
    application = QApplication([])
    assert application.platformName() == "offscreen"
    second = Instance(root, lambda: None)
    if sys.argv[1] == "--crash-owner":
        assert second.open()
        os._exit(94)
    try:
        sys.exit(int(second.open()))
    finally:
        second.close()
