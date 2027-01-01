"""Permanent regressions for library recovery, candidate trust and status."""

import os
import sqlite3
from contextlib import closing
from dataclasses import replace

import pytest
from offline_rc1_updates import Interrupted, change, refresh, snapshot, state
from PySide6.QtWidgets import QApplication, QMessageBox
from test_library_update import Source, finish, online

from spas import app, library_update, service
from spas.config import Config, Preferences
from spas.database import backup, previous_path
from spas.library_swap import activate, journal_path, recover_swap
from spas.panel_widgets import Page
from spas.wiki import WikiError


@pytest.fixture
def kit(tmp_path):
    source, opened = Source(), []

    def reopen():
        updater = library_update.LibraryUpdate(tmp_path / "dialogues.sqlite3", http_factory=source)
        opened.append(updater)
        online(updater)
        return updater

    try:
        yield reopen, source
    finally:
        for updater in reversed(opened):
            updater.close()


def prepare(updater, source):
    one = change(source, 1, 1, "QA alpha")
    refresh(updater)
    two = change(source, 2, 2, "QA bravo")
    refresh(updater, idle=False)
    return one, two


@pytest.mark.parametrize("cut", ["archive-complete", "recover-archive"])
def test_repeated_recovery_keeps_archived_identity(kit, monkeypatch, cut):
    reopen, source = kit
    updater = reopen()
    one, two = prepare(updater, source)
    journal = journal_path(updater.recovery)
    previous = previous_path(updater.path)
    original_replace = os.replace
    original_unlink = type(journal).unlink

    def interrupt_replace(src, dst):
        if (src, dst) == (updater.recovery, previous):
            raise Interrupted
        original_replace(src, dst)

    def interrupt_unlink(path, *args, **kwargs):
        if path == journal:
            raise Interrupted
        original_unlink(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(os, "replace", interrupt_replace)
        with pytest.raises(Interrupted):
            updater.install(None)
    with monkeypatch.context() as patch:
        if cut == "archive-complete":
            patch.setattr(type(journal), "unlink", interrupt_unlink)
        else:
            patch.setattr(os, "replace", interrupt_replace)
        with pytest.raises(Interrupted):
            recover_swap(updater.path, updater.recovery)
    assert journal.is_file()
    recover_swap(updater.path, updater.recovery)
    recover_swap(updater.path, updater.recovery)
    assert snapshot(updater) == (two, one, None)
    assert not updater.recovery.exists() and not journal.exists()


def test_legacy_ambiguous_backup_is_preserved(kit):
    reopen, source = kit
    updater = reopen()
    one, two = prepare(updater, source)
    finish(updater)
    finish(updater)
    three = change(source, 3, 3, "QA charlie")
    refresh(updater, idle=False)
    backup(previous_path(updater.path), updater.recovery)
    original = updater.recovery.read_bytes()
    updater.close()
    restarted = reopen()
    finish(restarted)
    assert restarted.swap_blocked and restarted.recovery.read_bytes() == original
    assert not restarted.rollback()
    assert snapshot(restarted) == (two, one, three)


@pytest.mark.parametrize("existing", ["absent", "corrupt"])
def test_local_first_install_or_replace_corrupt_library(kit, existing):
    reopen, source = kit
    updater = reopen()
    if existing == "corrupt":
        updater.path.write_bytes(b"not a database")
    path = updater.path.with_name("manual.json")
    change(source, 1, 1, "QA local import")
    path.write_bytes(source.data)
    updater.configure(Preferences(fixed=True))
    assert updater.import_file(path)
    finish(updater)
    assert snapshot(updater) == ((None, "QA local import", None, None), None, None)
    assert not updater.recovery.exists()


def test_interrupted_local_import_preserves_true_previous(kit, monkeypatch):
    reopen, source = kit
    updater = reopen()
    one, two = prepare(updater, source)
    finish(updater)
    finish(updater)
    path = updater.path.with_name("manual.json")
    change(source, 3, 3, "QA local import")
    path.write_bytes(source.data)
    assert updater.import_file(path)
    finish(updater, idle=False)

    def stop(_src, _dst):
        raise Interrupted

    with pytest.raises(Interrupted):
        activate(updater.path, updater.pending, updater.recovery, operation="import", commit=stop)
    updater.close()
    restarted = reopen()
    local = (None, "QA local import", None, None)
    assert snapshot(restarted) == (two, one, local)
    assert restarted.can_install()
    finish(restarted)
    finish(restarted)
    assert snapshot(restarted) == (local, two, None)


def test_failed_record_write_cannot_revive_old_candidate_after_restart(kit, monkeypatch):
    reopen, source = kit
    updater = reopen()
    one, two = prepare(updater, source)
    before = updater.record.read_bytes()
    change(source, 3, 1, "QA alpha")

    def denied(*_args):
        raise PermissionError("QA write denied")

    with monkeypatch.context() as patch:
        patch.setattr(library_update, "write_ini", denied)
        refresh(updater, download=False, idle=False)
    assert updater.remote.commit == source.commit and updater.record.read_bytes() == before
    assert updater.record_unverified and updater.record_guard.is_file()
    updater.close()
    restarted = reopen()
    assert restarted.remote.version == "2" and restarted.record_unverified
    finish(restarted)
    finish(restarted)
    assert snapshot(restarted) == (one, None, two)
    assert not restarted.can_install()
    refresh(restarted, download=False)
    assert not restarted.record_guard.exists() and not restarted.can_install()
    latest = change(source, 4, 4, "QA delta")
    refresh(restarted)
    assert snapshot(restarted) == (latest, one, None)


@pytest.mark.parametrize(
    "condition", ["missing", "corrupt", "partial-candidate", "partial-metadata"]
)
def test_unknown_candidate_provenance_is_never_local(kit, condition):
    reopen, source = kit
    updater = reopen()
    one, two = prepare(updater, source)
    updater.close()
    if condition == "missing":
        updater.record.unlink()
    elif condition == "corrupt":
        updater.record.write_bytes(b"\xff corrupt")
    else:
        field = "wiki_repository" if condition == "partial-candidate" else "wiki_dialogue_size"
        with closing(sqlite3.connect(updater.pending)) as db, db:
            db.execute("DELETE FROM metadata WHERE key=?", (field,))
    restarted = reopen()
    assert not restarted.can_install()
    finish(restarted)
    assert snapshot(restarted) == (one, None, two)


@pytest.mark.parametrize("action", ["cancel", "offline", "branch", "fixed"])
def test_late_download_does_not_replace_an_earlier_verified_candidate(kit, action):
    reopen, source = kit
    updater = reopen()
    one, two = prepare(updater, source)
    checked = updater.last_check
    change(source, 3, 3, "QA charlie")
    assert updater.check(download=True)
    updater.job.result(timeout=6)
    if action == "cancel":
        updater.cancel()
    elif action == "offline":
        updater.configure(Preferences())
    elif action == "branch":
        online(updater, branch="other")
    else:
        online(updater, fixed=True)
    finish(updater, idle=False)
    assert snapshot(updater) == (one, None, two)
    assert updater.remote.version == "2" and updater.last_check == checked
    assert not updater.incoming.exists() and not updater.record_guard.exists()


def test_file_identity_matches_successful_snapshot_across_unrelated_commit(kit):
    reopen, source = kit
    updater = reopen()
    one, two = prepare(updater, source)
    change(source, 3, 2, "QA bravo")
    refresh(updater, download=False, idle=False)
    assert updater.remote.commit == source.commit and updater.can_install()
    finish(updater)
    finish(updater)
    assert snapshot(updater) == (two, one, None)


def test_install_checks_current_settings_at_replace(kit, monkeypatch):
    reopen, source = kit
    updater = reopen()
    one, two = prepare(updater, source)

    def changed_at_commit(path, staged, recovery, *, operation, commit):
        def switch_to_offline(src, dst):
            updater.configure(Preferences())
            commit(src, dst)

        activate(path, staged, recovery, operation=operation, commit=switch_to_offline)

    monkeypatch.setattr(library_update, "activate", changed_at_commit)
    finish(updater)
    finish(updater)
    assert snapshot(updater) == (one, None, two)
    assert not updater.can_install() and not updater.recovery.exists()


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    qt = QApplication.instance() or QApplication([])
    assert qt.platformName() == "offscreen"
    monkeypatch.setattr(app, "list_windows", list)
    monkeypatch.setattr(service, "default_path", lambda: tmp_path / "dialogues.sqlite3")
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.Yes)
    config = Config(tmp_path / "config.ini")
    assert config.save(replace(config.saved, online=True))
    source, panels = Source(), []

    def open_panel():
        panel = app.Panel(Config(config.path), enable_tray=False)
        panel.ui_timer.stop()
        panel.service.updater.http_factory = source
        panel.show()
        panel.go(Page.LIBRARY)
        qt.processEvents()
        panels.append(panel)
        return panel

    try:
        yield open_panel, source
    finally:
        for panel in reversed(panels):
            panel.exit_program()
        qt.processEvents()


@pytest.mark.parametrize("failure", ["identical", "invalid", "config-write", "exit-before-poll"])
def test_rollback_only_fixes_after_verified_content(desktop, monkeypatch, failure):
    open_panel, source = desktop
    panel = open_panel()
    updater = panel.service.updater
    one, two = prepare(updater, source)
    finish(updater)
    finish(updater)
    previous = previous_path(updater.path)
    if failure == "identical":
        backup(updater.path, previous)
    elif failure == "invalid":
        previous.write_bytes(b"corrupt rollback target")
    panel.refresh_ui()
    panel.library_controls.rollback.click()
    assert not Config(panel.config.path).saved.fixed
    if failure == "exit-before-poll":
        updater.job.result(timeout=6)
        panel.exit_program()
    else:
        finish(updater)
        if failure == "config-write":
            with monkeypatch.context() as patch:
                patch.setattr(panel.config, "save", lambda *_: False)
                panel.refresh_ui()
            assert "固定设置无法保存" in updater.message
            assert not updater.can_install()
        else:
            panel.refresh_ui()
            assert "已恢复" not in updater.message
    succeeded = failure in ("config-write", "exit-before-poll")
    assert state(updater.path) == (one if succeeded else two)
    assert updater.rollback_fixed.exists() == succeeded
    assert not Config(panel.config.path).saved.fixed
    if succeeded:
        assert state(previous) == one
        panel.exit_program()
        restarted = open_panel()
        restarted.refresh_ui()
        assert Config(restarted.config.path).saved.fixed
        assert restarted.service.updater.preferences.fixed
        assert not updater.rollback_fixed.exists() and state(updater.path) == one


@pytest.mark.parametrize("kind", ["limit", "cancel"])
def test_page_shows_operation_result_and_candidate_after_reopening(desktop, kind):
    open_panel, source = desktop
    panel = open_panel()
    updater = panel.service.updater
    one, two = prepare(updater, source)
    panel.service.running = True
    before = updater.last_check
    change(source, 3, 3, "QA charlie")
    if kind == "limit":
        source.error = WikiError("数据源暂时限流")
        refresh(updater, download=False, idle=False)
        message = "限流"
    else:
        assert updater.check(download=True)
        updater.job.result(timeout=6)
        updater.cancel()
        finish(updater, idle=False)
        message = "取消"
    for _ in range(3):
        panel.go(Page.HOME)
        panel.go(Page.LIBRARY)
        panel.refresh_ui()
        labels = panel.library_controls
        assert labels.activity.isVisible() and message in labels.activity.text()
        assert (
            labels.pending_status.isVisible()
            and "关闭英文字幕后生效" in labels.pending_status.text()
        )
    assert updater.remote.version == "2" and updater.last_check == before
    assert snapshot(updater) == (one, None, two) and not panel.config.saved.fixed
    source.error = None
    change(source, 4, 1, "QA alpha")
    refresh(updater, download=False, idle=False)
    panel.refresh_ui()
    assert not updater.can_install() and "生效" not in labels.pending_status.text()
    panel.service.running = False


def test_page_does_not_advertise_switching_after_going_offline(desktop):
    open_panel, source = desktop
    panel = open_panel()
    updater = panel.service.updater
    panel.service.running = True
    change(source, 1, 1, "QA alpha")
    refresh(updater, idle=False)
    panel.refresh_ui()
    assert "关闭英文字幕后生效" in panel.library_controls.pending_status.text()
    assert panel.save_panel_preferences(online=False)
    labels = panel.library_controls
    assert "生效" not in labels.activity.text() and "生效" not in labels.pending_status.text()
    assert not updater.can_install() and updater.pending.is_file()
    panel.service.running = False
