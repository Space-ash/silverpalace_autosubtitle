import json
import ssl
from concurrent.futures import wait
from dataclasses import replace
from hashlib import sha1
from threading import Event

import pytest
from test_database import fixture

from spas import library_update
from spas.config import Preferences
from spas.database import previous_path
from spas.library_update import LibraryUpdate, library_info
from spas.wiki import DIALOGUE_FILE, VERSION_FILE, Cancelled, WikiError


def blob(data):
    return sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


class Source:
    def __init__(self):
        self.calls = []
        self.error = None
        self.hold = Event()
        self.resume = Event()
        self.block = False
        self.raw_wrong = False
        self.change(1)

    def change(self, commit, version="1.0", translation="A new translation.", schema="1.0"):
        self.commit = f"{commit:040x}"
        self.tree = f"{commit + 100:040x}"
        data = fixture()
        data["texts"]["1"]["en"] = translation
        data["_meta"]["schema_version"] = schema
        self.data = json.dumps(data).encode()
        self.version = json.dumps({"version": version}).encode()

    def __call__(self, stopped):
        self.stopped = stopped
        return self

    def check(self):
        if self.stopped.is_set():
            raise Cancelled("已取消")

    def bytes(self, url, _limit):
        self.check()
        self.calls.append(url)
        if self.error:
            raise self.error
        if "/commits/" in url:
            return json.dumps({"sha": self.commit, "commit": {"tree": {"sha": self.tree}}}).encode()
        if "/trees/" in url:
            return json.dumps(
                {
                    "tree": [
                        {
                            "path": name,
                            "mode": "100644",
                            "type": "blob",
                            "sha": blob(data),
                            "size": len(data),
                        }
                        for name, data in ((VERSION_FILE, self.version), (DIALOGUE_FILE, self.data))
                    ],
                }
            ).encode()
        assert url.endswith(f"/{self.commit}/{VERSION_FILE}")
        return self.version

    def read(self, url, _limit, stream, *, expected, progress):
        self.calls.append(url)
        assert expected == len(self.data) and url.endswith(f"/{self.commit}/{DIALOGUE_FILE}")
        if self.block:
            self.hold.set()
            self.stopped.wait(4)
        self.check()
        data = b"x" * expected if self.raw_wrong else self.data
        stream.write(data)
        progress(expected, expected)


def finish(updater, *, idle=True):
    for _ in range(4):
        if not updater.job:
            updater.poll(idle)
            return
        done, pending = wait([updater.job], timeout=6)
        assert done and not pending
        updater.poll(idle)
    assert not updater.job


@pytest.fixture
def update(tmp_path):
    source = Source()
    clock = [1_800_000_000.0]
    service = LibraryUpdate(
        tmp_path / "dialogues.sqlite3", http_factory=source, clock=lambda: clock[0]
    )
    try:
        yield service, source, clock
    finally:
        service.close()


def online(service, **values):
    service.configure(replace(Preferences(), online=True, **values))


def test_updates_are_opt_in_and_candidate_waits_for_stopped_subtitles(update):
    service, source, _ = update
    assert not service.check(download=True) and not source.calls
    online(service)
    assert service.check(download=True) and not service.check(download=True)
    assert not service.import_file(service.path.with_name("fixture.json"))
    finish(service, idle=False)
    assert not service.path.exists() and service.pending.exists()
    assert "关闭英文字幕" in service.message
    service.poll(True)
    finish(service)
    assert library_info(service.path)["wiki_version"] == "1.0"
    first = service.path.read_bytes()
    source.change(2, translation="An erratum.")
    assert service.check(download=True)
    finish(service)
    assert service.path.read_bytes() != first
    assert previous_path(service.path).exists()
    assert service.rollback()
    finish(service)
    assert library_info(service.path)["wiki_dialogue_blob"] != blob(source.data)


def test_metadata_only_and_irrelevant_changes_avoid_download(update):
    service, source, _ = update
    online(service)
    service.check(download=True)
    finish(service)
    initial = len([call for call in source.calls if call.endswith(DIALOGUE_FILE)])
    source.change(3, version="2.3")
    service.check()
    finish(service)
    assert library_info(service.path)["wiki_version"] == "2.3"
    source.change(4, version="2.3")
    service.check(download=True)
    finish(service)
    assert [call for call in source.calls if call.endswith(DIALOGUE_FILE)] and initial == 1
    assert len([call for call in source.calls if call.endswith(DIALOGUE_FILE)]) == initial
    assert "当前版本" in service.message


def test_automatic_checks_refresh_once_per_day_and_respect_offline_fixed(update):
    service, source, clock = update
    online(service, auto_check=True, auto_download=True, fixed=True)
    service.maybe_check()
    finish(service)
    calls = len(source.calls)
    service.maybe_check()
    assert len(source.calls) == calls and not service.path.exists()
    clock[0] += 86401
    service.maybe_check()
    finish(service)
    assert len(source.calls) == calls + 1
    service.configure(Preferences())
    clock[0] += 86401
    service.maybe_check()
    assert len(source.calls) == calls + 1


def test_cancel_corrupt_unknown_schema_and_network_failure_preserve_active(update):
    service, source, _ = update
    online(service)
    service.check(download=True)
    finish(service)
    original = service.path.read_bytes()
    source.change(2, translation="Other.")
    source.block = True
    service.check(download=True)
    assert source.hold.wait(4)
    service.cancel()
    finish(service)
    assert "取消" in service.message and not service.pending.exists()
    source.block = False
    source.raw_wrong = True
    service.check(download=True)
    finish(service)
    assert "文件标识" in service.message
    source.raw_wrong = False
    source.change(3, schema="2.0", translation="Other.")
    service.check(download=True)
    finish(service)
    assert "失败" in service.message
    for exc in (WikiError("数据源暂时限流"), OSError("offline"), ssl.SSLError("certificate")):
        source.error = exc
        service.check()
        finish(service)
        assert "失败" in service.message
    assert service.path.read_bytes() == original


def test_disk_failure_then_restart_recovers_staged_library(update, monkeypatch):
    service, source, clock = update
    online(service)
    service.check(download=True)
    finish(service)
    before = service.path.read_bytes()
    source.change(2, translation="Other.")
    service.check(download=True)
    finish(service, idle=False)
    original_replace = library_update.os.replace

    def replace_file(src, dst):
        if src == service.pending and dst == service.path:
            raise PermissionError("fixture")
        return original_replace(src, dst)

    with monkeypatch.context() as patcher:
        patcher.setattr(library_update.os, "replace", replace_file)
        service.poll(True)
        finish(service)
        assert service.install_failed and service.path.read_bytes() == before
    service.close()
    reopened = LibraryUpdate(service.path, http_factory=source, clock=lambda: clock[0])
    try:
        online(reopened, fixed=True)
        reopened.poll(True)
        assert not reopened.job and reopened.pending.is_file()
        online(reopened)
        reopened.poll(True)
        finish(reopened)
        assert library_info(service.path)["wiki_dialogue_blob"] == blob(source.data)
    finally:
        reopened.close()


def test_close_cancels_active_download(update):
    service, source, _ = update
    source.block = True
    online(service)
    service.check(download=True)
    assert source.hold.wait(4)
    service.close()
    assert source.stopped.is_set() and not service.path.exists() and not service.pending.exists()
