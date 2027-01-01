import json
from ctypes import addressof, wintypes
from dataclasses import replace
from threading import Event
from types import SimpleNamespace

import numpy as np
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from test_database import fixture as wiki_fixture

from spas import app, service
from spas.config import Config, Preferences
from spas.controls import Hotkeys, RegistrationError
from spas.game import Window
from spas.geometry import Rect, Target
from spas.hotkey_page import CaptureKey
from spas.model import Line, Match
from spas.panel_widgets import Page
from spas.pipeline import Result, State, Ticket
from spas.reading import Reading
from spas.service import Mode, Service
from spas.shortcuts import Action, native_binding
from spas.worker import Session, Snapshot


class Layer:
    ticket = presentation = None
    reused = False

    def __init__(self, _fonts=None):
        self.frames = []
        self.shown = False

    def display(self, target, text, *, ticket=None, **_):
        self.frames.append((target, text))
        self.ticket = ticket
        self.shown = self.shown or bool(text)
        return True

    def hide(self, reason):
        self.ticket = None
        self.shown = False

    def close(self):
        self.hide("close")


class Listener:
    def __init__(self, worker, resolver, latency, notify, predict):
        self.latest = State()
        self.stopped = False
        self.stop_event = SimpleNamespace(set=self.shutdown)
        self.resolver = resolver
        self.predict = predict
        self.starts = 0

    def start(self):
        self.starts += 1

    def join(self):
        assert self.stopped

    def shutdown(self):
        self.stopped = True


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    qt = QApplication.instance() or QApplication([])
    rect = Rect(0, 0, 1280, 720)
    target = Target(101, 102, rect, rect, rect, "test", 96)
    windows = [Window("game.exe", "fixture", (101, 102))]
    desktop = SimpleNamespace(
        windows=windows, foreground=target, target=target, path=tmp_path, conflicts=()
    )
    monkeypatch.setattr(app, "list_windows", lambda: desktop.windows)
    monkeypatch.setattr(
        app,
        "window_exists",
        lambda identity: any(window.identity == identity for window in desktop.windows),
    )
    monkeypatch.setattr(service, "foreground", lambda _: desktop.foreground)
    monkeypatch.setattr(service, "default_path", lambda: tmp_path / "dialogues.sqlite3")
    monkeypatch.setattr(service, "Overlay", Layer)
    monkeypatch.setattr(service, "Listener", Listener)

    def attach(hotkeys, enabled):
        hotkeys.enabled = enabled
        hotkeys.registered = (
            {
                action
                for action, keys in hotkeys.bindings.items()
                if keys and keys not in desktop.conflicts
            }
            if enabled
            else set()
        )
        hotkeys.errors = (
            [
                RegistrationError(action, keys, 1409)
                for action, keys in hotkeys.bindings.items()
                if keys in desktop.conflicts
            ]
            if enabled
            else []
        )

    monkeypatch.setattr(Hotkeys, "attach", attach)
    panels = []

    def open_panel():
        panel = app.Panel(Config(tmp_path / "config.ini"), diagnostics=True)
        panel.ui_timer.stop()
        panel.service.timer.stop()
        panel.service.worker.shutdown()
        panels.append(panel)
        return panel

    desktop.open_panel = open_panel
    yield desktop
    for panel in panels:
        panel.exit_program()
    qt.processEvents()


def test_panel_modes_and_restore(desktop):
    panel = desktop.open_panel()
    run = panel.service
    panel.window_test()
    assert not run.running
    panel.windows.setCurrentIndex(1)
    panel.window_test()
    assert run.running and run.overlay.frames[-1][0] == desktop.target
    assert run.worker.latest.session is None
    panel.window_test()
    panel.test_mode.setCurrentIndex(1)
    panel.window_test()
    assert run.worker.latest.session.target == desktop.target
    assert len(run.overlay.frames) == 1
    panel.window_test()
    panel.test_mode.setCurrentIndex(2)
    panel.backend.setCurrentIndex(2)
    panel.window_test()
    previous = run.worker.latest.session
    assert previous.backend == 2 and len(run.overlay.frames) == 2
    desktop.foreground = None
    run.tick()
    assert run.worker.latest.session is None and not run.overlay.shown
    desktop.foreground = desktop.target
    run.tick()
    assert run.worker.latest.session.generation > previous.generation
    assert len(run.overlay.frames) == 3


def test_service_waits_for_fresh_display_and_keeps_an_older_confirmed_generation():
    run = SimpleNamespace(rendered_ticket=None)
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
    stale = State(session, 1, "精确匹配", result, observed_at=1.1, display=result)
    assert Service.dialogue(run, frame, stale) is None
    ready = State(session, 1, "精确匹配", result, observed_at=1.2, display=result)
    assert Service.dialogue(run, frame, ready) == "See you tomorrow."
    waiting = State(session, 2, "等待文字稳定", observed_at=1.2, display=result)
    assert Service.dialogue(run, frame, waiting) == "See you tomorrow."
    cleared = State(session, 2, "无对白", observed_at=1.2)
    assert Service.dialogue(run, frame, cleared) == ""


def test_native_message_pauses_and_restarts_capture(desktop):
    desktop.conflicts = ("Ctrl+Shift+H",)
    panel = desktop.open_panel()
    panel.windows.setCurrentIndex(1)
    panel.begin(Mode.LISTEN)
    run = panel.service
    previous = run.worker.latest.session
    assert run.hotkeys.enabled

    def hotkey(key, modifiers, vk):
        message = wintypes.MSG(message=0x0312, wParam=key, lParam=(vk << 16) | modifiers)
        assert run.hotkeys.nativeEventFilter(b"windows_dispatcher_MSG", addressof(message)) == (
            True,
            0,
        )

    hotkey(Action.PAUSE, 6, 0x50)
    assert run.paused and run.worker.latest.session is None and not run.overlay.shown
    hotkey(Action.PAUSE, 6, 0x50)
    assert not run.paused and run.worker.latest.session.generation > previous.generation
    desktop.foreground = None
    run.tick()
    panel.refresh_ui()
    assert not run.hotkeys.enabled and not run.hotkeys.errors
    panel.go(Page.KEYS)
    assert "Ctrl+Shift+H" in panel.keys.status.text() and "1409" in panel.keys.status.text()


@pytest.mark.parametrize(
    ("center", "height", "placement"), [(84, 10, "default"), (90, 6, "below"), (95, 18, "above")]
)
def test_panel_calibration_keeps_capture_and_subtitle_apart(desktop, center, height, placement):
    client = Rect(-1920, 20, 1920, 1200)
    desktop.foreground = replace(desktop.target, client=client, bounds=client, monitor=client)
    # Legacy config may request a location the interactive editor now blocks.
    prefs = replace(Preferences(), roi_center=center, roi_height=height)
    Config(desktop.path / "config.ini").save(prefs)
    panel = desktop.open_panel()
    panel.windows.setCurrentIndex(1)
    panel.test_mode.setCurrentIndex(2)
    panel.window_test()

    run = panel.service
    session = run.worker.latest.session
    assert session is not None
    run.tick()
    assert run.worker.latest.session is session
    overlay_target, _ = run.overlay.frames[-1]
    assert overlay_target is session.target
    crop = overlay_target.chinese
    english = overlay_target.english
    assert crop.y + crop.h <= client.y + client.h
    assert english.y >= client.y and english.y + english.h <= client.y + client.h
    if placement == "default":
        assert english == client.english
    elif placement == "below":
        assert english.y == crop.y + crop.h + 6
    else:
        assert english.y + english.h == crop.y - 6
        assert crop.y + crop.h == client.y + client.h
    assert Config(desktop.path / "config.ini").saved.roi_center == center


def test_panel_center_steps_by_a_tenth_and_reopens_at_that_value(desktop, monkeypatch):
    panel = desktop.open_panel()
    panel.go(Page.APPEARANCE)
    editor = panel.appearance
    center = editor.controls["roi_center"]
    assert center.value() == 86.0
    assert center.decimals() == 1
    center.stepUp()
    assert editor.draft.roi_center == 86
    monkeypatch.setattr(app.QMessageBox, "warning", lambda *_: app.QMessageBox.Yes)
    editor.unlock()
    editor.sync()
    center.stepUp()
    assert center.value() == pytest.approx(86.1)
    assert editor.draft.roi_center == pytest.approx(86.1)
    assert panel.preferences.roi_center == 86
    editor.save()
    assert not editor.unlocked
    panel.close()
    reopened = desktop.open_panel()
    assert reopened.appearance.draft.roi_center == pytest.approx(86.1)
    assert reopened.preferences.crop(Rect(0, 0, 1920, 1200)).y == 985


def test_appearance_draft_drag_safety_and_capture_boundary(desktop, monkeypatch):
    panel = desktop.open_panel()
    panel.windows.setCurrentIndex(1)
    panel.begin(Mode.LISTEN)
    panel.go(Page.APPEARANCE)
    take = panel.service.worker.latest.session
    view = panel.appearance
    view.aspect.setCurrentIndex(1)
    view.long.setChecked(True)
    view.zoom.setChecked(True)
    scene = view.scene
    assert scene.zoomed
    scene.resize(360, 180)
    assert not scene.grab().isNull()
    assert scene.bitmap_key[2] == 1200
    view.controls["size"].setValue(40)
    assert panel.preferences.size == 34
    view.move_box("english", 50, 65)
    assert 90 < view.draft.english_y < 95 and view.valid(view.draft)
    view.controls["english_y"].setValue(85)
    assert not view.save_button.isEnabled()
    view.discard()
    view.controls["size"].setValue(40)
    view.save()
    assert panel.preferences.size == 40
    assert panel.service.worker.latest.session is take

    monkeypatch.setattr(app.QMessageBox, "warning", lambda *_: app.QMessageBox.Yes)
    view.unlock()
    view.controls["roi_width"].setValue(61)
    view.save()
    newer = panel.service.worker.latest
    assert newer.session.generation > take.generation and newer.image is None
    assert not view.unlocked
    view.unlock()
    panel.go(Page.DIAGNOSTICS)
    assert not view.unlocked


def test_custom_hotkey_conflict_rolls_back_and_receive_test_is_passive(desktop):
    panel = desktop.open_panel()
    panel.windows.setCurrentIndex(1)
    panel.begin(Mode.LISTEN)
    panel.go(Page.KEYS)
    run = panel.service
    session = run.worker.latest.session
    desktop.conflicts = ("F7",)
    panel.keys.edit(Action.PAUSE, "F7")
    panel.keys.commit()
    assert "1409" in panel.keys.message and panel.preferences.pause_key == "Ctrl+Shift+P"
    assert run.hotkeys.bindings[Action.PAUSE] == panel.preferences.pause_key
    desktop.conflicts = ()
    panel.keys.commit()
    assert Config(desktop.path / "config.ini").saved.pause_key == "F7"

    run.start_hotkey_test(panel.identity, Action.PAUSE, "F7")
    mod, vk = native_binding("F7")
    message = wintypes.MSG(message=0x0312, wParam=Action.PAUSE, lParam=(vk << 16) | mod)
    assert run.hotkeys.nativeEventFilter(b"windows_generic_MSG", addressof(message)) == (True, 0)
    assert "WM_HOTKEY × 1" in run.hotkey_report and not run.paused
    assert run.worker.latest.session is session
    desktop.foreground = None
    run.tick_hotkey_test()
    assert not run.hotkey_test and not run.hotkeys.enabled
    assert run.hotkeys.bindings[Action.PAUSE] == "F7"


def test_shortcut_dialog_rejects_pure_modifier_and_reads_function_key(desktop):
    panel = desktop.open_panel()
    capture = CaptureKey(panel, "fixture")
    QTest.keyClick(capture, Qt.Key_Control)
    assert capture.value is None
    QTest.keyClick(capture, Qt.Key_F7)
    assert capture.value == "F7"
    chord = CaptureKey(panel, "fixture")
    QTest.keyClick(chord, Qt.Key_R, Qt.ControlModifier | Qt.ShiftModifier)
    assert chord.value == "Ctrl+Shift+R"


def test_pages_and_pause_share_one_listener_and_do_not_clear_subtitles(desktop):
    panel = desktop.open_panel()
    panel.windows.setCurrentIndex(1)
    panel.begin(Mode.LISTEN)
    run = panel.service
    listener = run.listener

    def publish(line=None):
        session = run.worker.latest.session
        if line:
            ticket = Ticket(session, 1, 1, 1.0)
            match = Match("精确匹配", 100, Line("demo", "我们明天再见", line))
            result = Result(ticket, Reading("我们明天再见", 0.99), match, 20, 1)
            listener.latest = State(session, 1, "精确匹配", result, observed_at=1.2, display=result)
        else:
            listener.latest = State(session, 2, "未检测到居中对白", observed_at=1.2)
        image = np.zeros((10, 10, 3), dtype=np.uint8)
        run.worker.latest = Snapshot(session, 2, timestamp=1.2, image=image)
        run.tick()

    publish("See you tomorrow.")
    assert run.overlay.shown and run.overlay.frames[-1][1] == "See you tomorrow."
    session = run.worker.latest.session
    for page in (Page.DIAGNOSTICS, Page.LIBRARY, Page.HOME):
        panel.go(page)
        assert run.worker.latest.session is session and run.overlay.shown
        assert run.listener is listener and listener.starts == 1 and run.hotkeys.enabled
    publish()
    assert run.overlay.shown and run.overlay.frames[-1][1] == ""
    panel.pause_or_resume()
    assert not run.overlay.shown and run.worker.latest.session is None
    desktop.foreground = None
    run.tick()
    desktop.foreground = desktop.target
    run.tick()
    assert run.paused and run.worker.latest.session is None
    panel.pause_or_resume()
    publish("The next morning.")
    desktop.foreground = None
    run.tick()
    assert not run.overlay.shown
    desktop.foreground = desktop.target
    run.tick()
    publish("The ferry is here.")
    assert run.overlay.shown
    release = Event()
    listener.join = lambda: release.wait(2)
    try:
        run.stop()
        panel.begin(Mode.LISTEN)
        assert not run.running and listener.stopped
    finally:
        release.set()
    run.cleanup.result(timeout=2)
    panel.refresh_ui()
    panel.begin(Mode.LISTEN)
    assert run.listener is not listener and run.listener.starts == 1
    panel.close()
    assert run.closed and not run.hotkeys.enabled and run.worker.latest.session is None


def test_window_preferences_restore_with_new_identity_and_require_choice_when_ambiguous(desktop):
    path = desktop.path / "config.ini"
    Config(path).save(replace(Preferences(), process="GAME.exe", predict=False, width=710))
    panel = desktop.open_panel()
    assert panel.identity == (101, 102) and not panel.predict.isChecked()
    assert panel.width() == 710
    desktop.windows = [Window("game.exe", "new instance", (301, 302))]
    panel.close()
    next_panel = desktop.open_panel()
    assert next_panel.identity == (301, 302)
    next_panel.close()
    desktop.windows.append(Window("game.exe", "another client", (401, 402)))
    ambiguous = desktop.open_panel()
    assert ambiguous.identity is None and ambiguous.ambiguous
    ambiguous.windows.setCurrentIndex(2)
    ambiguous.select_window()
    ambiguous.populate()
    assert ambiguous.identity == (401, 402)


def test_backend_saved_only_after_success_and_reset_keeps_library(desktop, monkeypatch):
    panel = desktop.open_panel()
    run = panel.service
    panel.windows.setCurrentIndex(1)
    panel.test_mode.setCurrentIndex(1)
    panel.backend.setCurrentIndex(2)
    panel.window_test()
    session = run.worker.latest.session
    run.worker.latest = Snapshot(session, status="近黑帧，需换场景复测")
    run.tick()
    assert run.successful_backend is None
    frame = np.full((10, 10, 3), 20, dtype=np.uint8)
    run.worker.latest = Snapshot(session, status="已取帧", image=frame)
    run.tick()
    assert run.successful_backend == 2
    panel.window_test()
    assert Config(desktop.path / "config.ini").saved.backend == "bitblt"
    run.path.write_bytes(b"existing library fixture")
    monkeypatch.setattr(app.QMessageBox, "question", lambda *_: app.QMessageBox.Yes)
    panel.reset_preferences()
    assert Config(desktop.path / "config.ini").saved == Preferences()
    assert run.path.read_bytes() == b"existing library fixture"
    assert panel.identity is None


def test_offline_import_unlocks_listening_and_library_remains_available_after_restart(desktop):
    panel = desktop.open_panel()
    run = panel.service
    assert not run.has_library and panel.start.text() == "获取台词库"
    source = desktop.path / "fixture.json"
    source.write_text(json.dumps(wiki_fixture()), encoding="utf-8")
    run.import_file(source)
    run.updater.job.result(timeout=5)
    panel.refresh_ui()
    run.updater.job.result(timeout=5)
    panel.refresh_ui()
    panel.go(Page.LIBRARY)
    assert run.has_library and "2 条" in panel.library.text()
    assert "SilverPalaceWiki" in panel.library_details.text()
    panel.close()
    desktop.foreground = None
    reopened = desktop.open_panel()
    assert reopened.service.has_library
    reopened.windows.setCurrentIndex(1)
    reopened.select_window()
    reopened.start.click()
    assert reopened.service.running and reopened.service.listener is not None


def test_ordinary_panel_has_only_normal_pages_and_theme_toggle(desktop):
    panel = app.Panel(Config(desktop.path / "normal.ini"))
    try:
        assert tuple(panel.page_widgets) == (
            Page.HOME,
            Page.APPEARANCE,
            Page.KEYS,
            Page.LIBRARY,
            Page.PREFERENCES,
        )
        assert not hasattr(panel, "key_test") and not hasattr(panel, "frame_preview")
        for theme in ("gold", "mist", "pine", "warm"):
            assert panel.save_panel_preferences(theme=theme)
            assert panel.property("theme") == theme
        panel.go(Page.PREFERENCES)
        was = panel.predict.isChecked()
        QTest.keyClick(panel.predict, Qt.Key_Space)
        assert panel.preferences.predict != was
        assert Config(panel.config.path).saved.theme == "warm"
    finally:
        panel.exit_program()


def test_tray_keeps_listening_and_recovers_if_tray_goes_away(desktop, monkeypatch):
    panel = desktop.open_panel()
    panel.windows.setCurrentIndex(1)
    panel.begin(Mode.LISTEN)
    run = panel.service
    listener = run.listener
    available = True
    tray = SimpleNamespace(show=lambda: None, hide=lambda: None)
    monkeypatch.setattr(app.QSystemTrayIcon, "isSystemTrayAvailable", lambda: available)
    monkeypatch.setattr(app, "Tray", lambda _: tray)
    panel.save_panel_preferences(close_behavior="tray")
    panel.close()
    assert panel.in_tray and not panel.isVisible()
    assert run.listener is listener and not listener.stopped
    available = False
    panel.refresh_ui()
    assert not panel.in_tray and panel.isVisible()
    panel.exit_program()
    assert run.closed and listener.stopped
