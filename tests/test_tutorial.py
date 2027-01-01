"""Offline first-run behavior and one-time library consent."""

from dataclasses import replace

import pytest
from PySide6.QtWidgets import QApplication, QFileDialog
from test_library_update import Source, finish

from spas import app, controls, service
from spas.config import Config, Preferences, write_ini
from spas.library_update import LibraryUpdate, library_info
from spas.panel_widgets import Page
from spas.shortcuts import Action
from spas.startup import TUTORIAL_REQUEST, request_tutorial
from spas.tutorial import TutorialState
from spas.wiki import WikiError


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    assert qt.platformName() == "offscreen"
    monkeypatch.setattr(app, "list_windows", list)
    monkeypatch.setattr(app, "window_exists", lambda _: False)
    monkeypatch.setattr(service, "default_path", lambda: tmp_path / "dialogues.sqlite3")
    monkeypatch.setattr(controls.user32, "RegisterHotKey", lambda *_: True)
    monkeypatch.setattr(controls.user32, "UnregisterHotKey", lambda *_: True)
    source = Source()
    panel = app.Panel(Config(tmp_path / "config.ini"), enable_tray=False)
    panel.service.updater.http_factory = source
    panel.show()
    yield panel, source
    panel.exit_program()
    qt.processEvents()


def test_fresh_tutorial_resumes_and_skip_survives_reopening(desktop):
    panel, source = desktop
    state = panel.tutorial_state
    assert state.should_offer(existing=False) and not state.should_offer(existing=True)
    panel.show_tutorial()
    tutorial = panel.tutorial
    assert tutorial.isVisible() and tutorial.step == 0
    tutorial.next.click()
    assert tutorial.step == 1 and not source.calls
    tutorial.reject()
    reopened = TutorialState(state.path)
    assert reopened.should_offer(existing=True) and reopened.step == 1
    panel.show_tutorial()
    assert panel.tutorial.step == 1
    panel.tutorial.skip.click()
    skipped = TutorialState(state.path)
    assert skipped.status == "skipped" and not skipped.should_offer(existing=False)
    assert Config(panel.config.path).saved == Preferences()
    panel.show_tutorial()
    assert panel.tutorial.step == 0
    panel.tutorial.reject()
    assert TutorialState(state.path).status == "skipped"


def test_one_time_download_keeps_online_preferences_unchanged(desktop):
    panel, source = desktop
    before = replace(panel.preferences, name="Fixture", theme="mist", roi_width=55, pause_key="F7")
    assert panel.apply_config(before)
    panel.show_tutorial()
    tutorial = panel.tutorial
    tutorial.next.click()
    tutorial.repository.setText("fixture/custom")
    tutorial.branch.setText("qa")
    tutorial.get.click()
    updater = panel.service.updater
    finish(updater)
    panel.service.reload_library()
    tutorial.refresh()
    assert panel.service.has_library and "已就绪" in tutorial.library.text()
    assert library_info(updater.path)["wiki_repository"] == "fixture/custom"
    assert all("/fixture/custom/" in call for call in source.calls)
    tutorial.next.click()
    assert not tutorial.start.isEnabled()
    tutorial.next.click()
    assert tutorial.step == 3 and "F7" in tutorial.key_labels[Action.PAUSE].text()
    tutorial.next.click()
    assert TutorialState(panel.tutorial_state.path).status == "complete"
    assert Config(panel.config.path).saved == before


def test_failed_online_tutorial_can_import_offline(desktop, tmp_path, monkeypatch):
    panel, source = desktop
    panel.show_tutorial()
    tutorial = panel.tutorial
    tutorial.next.click()
    source.error = WikiError("模拟限流")
    tutorial.get.click()
    updater = panel.service.updater
    finish(updater, idle=False)
    tutorial.refresh()
    assert "限流" in tutorial.progress.text() and tutorial.get.isEnabled()
    json_file = tmp_path / "本地 台词.json"
    json_file.write_bytes(source.data)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(json_file), "JSON"))
    tutorial.import_button.click()
    finish(updater)
    panel.service.reload_library()
    tutorial.refresh()
    assert panel.service.has_library and "本地导入" in tutorial.library.text()
    assert not panel.config.saved.online


def test_installer_request_opens_tutorial_once_for_existing_user(desktop, tmp_path, monkeypatch):
    panel, _ = desktop
    panel.tutorial_state.save(0, "skipped")
    monkeypatch.setattr("spas.startup.data_root", lambda: tmp_path)
    request_tutorial()
    request_tutorial()
    marker = tmp_path / TUTORIAL_REQUEST
    assert marker.is_file() and panel.tutorial is None
    panel.show_startup_tutorial(existing=True)
    assert panel.tutorial.isVisible() and not marker.exists()
    panel.tutorial.reject()
    panel.show_startup_tutorial(existing=True)
    assert panel.tutorial is None and panel.tutorial_state.status == "skipped"


def test_old_tutorial_resumes_and_fourth_page_opens_existing_shortcuts(desktop, monkeypatch):
    panel, _ = desktop
    path = panel.tutorial_state.path
    write_ini(path, {"version": 1, "step": 2, "status": "active"})
    panel.tutorial_state = TutorialState(path)
    panel.show_startup_tutorial(existing=True)
    assert panel.tutorial.step == 2
    panel.tutorial.next.click()
    assert "4 / 4" in panel.tutorial.heading.text()
    assert "Ctrl+Shift+P" in panel.tutorial.key_labels[Action.PAUSE].text()
    assert TutorialState(path).step == 3
    opened = []
    monkeypatch.setattr(
        "spas.tutorial.QDesktopServices.openUrl", lambda url: opened.append(url.toString())
    )
    panel.tutorial.open_feedback()
    assert opened == ["https://github.com/Space-ash/silverpalace_autosubtitle/issues"]
    panel.tutorial.open_shortcuts()
    assert panel.page_id == Page.KEYS and panel.tutorial is None
    panel.show_tutorial()
    panel.tutorial.next.click()
    assert TutorialState(path).status == "complete"


def test_application_update_preference_is_separate_from_wiki(desktop):
    panel, source = desktop
    assert panel.application_updates.enabled and not panel.preferences.online
    panel.preference_controls.app_auto_check.click()
    prefs = Config(panel.config.path).saved
    assert not prefs.app_auto_check and not prefs.online and not prefs.auto_check
    assert not panel.application_updates.enabled and not source.calls


def test_interrupted_one_time_permission_is_not_persisted(tmp_path):
    source = Source()
    path = tmp_path / "dialogues.sqlite3"
    updater = LibraryUpdate(path, http_factory=source)
    try:
        assert not updater.check(download=True) and not source.calls
        assert updater.check_once("fixture/custom", "main")
        finish(updater, idle=False)
        assert updater.can_install() and not path.exists()
    finally:
        updater.close()
    reopened = LibraryUpdate(path, http_factory=source)
    try:
        finish(reopened)
        assert reopened.pending.is_file() and not path.exists() and not reopened.can_install()
        reopened.configure(Preferences(fixed=True))
        assert not reopened.check_once("fixture/custom", "main")
    finally:
        reopened.close()


def test_cancel_one_time_before_activation(tmp_path):
    source = Source()
    updater = LibraryUpdate(tmp_path / "dialogues.sqlite3", http_factory=source)
    try:
        assert updater.check_once("fixture/custom", "main")
        finish(updater, idle=False)
        updater.cancel_once()
        finish(updater)
        assert not updater.path.exists() and not updater.can_install()
    finally:
        updater.close()
