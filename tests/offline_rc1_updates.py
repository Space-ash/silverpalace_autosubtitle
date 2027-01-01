"""RC.1 acceptance cases. Run explicitly in the isolated QA subprocess."""

import json
import os
import subprocess
import sys
from contextlib import closing
from datetime import datetime, timedelta
from io import BytesIO
from pathlib import Path
from threading import Event
from urllib.error import HTTPError

import pytest
from offline_rc1_runner import guard
from test_library_update import Source, blob, finish, online

from spas import library_update as impl
from spas.config import Config, Preferences
from spas.database import backup, connect_readonly, previous_path
from spas.wiki import DIALOGUE_FILE, Http, WikiError


class Interrupted(Exception):
    """Injected process interruption after a filesystem operation."""


def state(path):
    if not path.exists():
        return None
    with closing(connect_readonly(path)) as db:
        assert db.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        fields = dict(db.execute("SELECT key,value FROM metadata"))
        translation = db.execute("SELECT en FROM texts WHERE id='1'").fetchone()[0]
    return (
        fields.get("wiki_version"),
        translation,
        fields.get("wiki_dialogue_blob"),
        fields.get("wiki_version_blob"),
    )


def snapshot(service):
    return tuple(
        state(path) for path in (service.path, previous_path(service.path), service.pending)
    )


@pytest.fixture
def factory(tmp_path):
    source = Source()
    clock = [1_800_000_000.0]
    opened = []

    def open_updater():
        service = impl.LibraryUpdate(
            tmp_path / "dialogues.sqlite3", http_factory=source, clock=lambda: clock[0]
        )
        opened.append(service)
        online(service)
        return service

    yield open_updater, source, clock
    for service in reversed(opened):
        service.close()


def change(source, commit, version, body):
    source.change(commit, version=str(version), translation=body)
    return str(version), body, blob(source.data), blob(source.version)


def refresh(service, *, download=True, idle=True):
    assert service.check(download=download)
    finish(service, idle=idle)


@pytest.mark.parametrize("cut", ["manual", "before-replace", "after-replace", "metadata-record"])
def test_swap_recovery(factory, monkeypatch, cut):
    open_updater, source, clock = factory
    service = open_updater()
    one = change(source, 1, 1, "QA alpha")
    refresh(service)
    two = change(source, 2, 2, "QA bravo")
    refresh(service)
    three = change(source, 3, 3, "QA charlie")
    if cut == "metadata-record":
        last_success = service.last_check
        clock[0] += 600
        assert service.check(download=True)
        service.job.result(timeout=6)
        with monkeypatch.context() as patch:

            def stop_write(*_):
                raise Interrupted

            patch.setattr(impl, "write_ini", stop_write)
            with pytest.raises(Interrupted):
                service.poll(False)
        service.close()
        reopened = open_updater()
        assert reopened.last_check == last_success and reopened.remote.version == "2"
        assert snapshot(reopened) == (two, one, three)
        refresh(reopened)
        assert snapshot(reopened) == (three, two, None) and reopened.remote.version == "3"
        return

    refresh(service, idle=False)
    assert snapshot(service) == (two, one, three)
    if cut == "manual":
        backup(service.path, service.recovery)
    else:
        replace = impl.os.replace

        def interrupted_replace(src, dst):
            if cut == "before-replace" and (src, dst) == (service.pending, service.path):
                raise Interrupted
            if cut == "after-replace" and (src, dst) == (
                service.recovery,
                previous_path(service.path),
            ):
                raise Interrupted
            return replace(src, dst)

        with monkeypatch.context() as patch:
            patch.setattr(impl.os, "replace", interrupted_replace)
            with pytest.raises(Interrupted):
                impl.activate(service.path, service.pending, service.recovery)
    assert state(service.recovery) == two
    service.close()
    reopened = open_updater()
    recovered = snapshot(reopened)
    assert not reopened.recovery.exists()
    config = Config(reopened.path.with_name("config.ini"))
    assert config.save(Preferences(online=True, fixed=True))
    reopened.configure(Config(config.path).saved)
    assert reopened.rollback()
    finish(reopened)
    message = reopened.message
    rolled_back = snapshot(reopened)
    reopened.close()
    restarted = open_updater()
    restarted.configure(Config(config.path).saved)
    finish(restarted)
    print(
        f"{cut}: recovered={recovered}; rolled_back={rolled_back}; {message}; fixed={restarted.preferences.fixed}"
    )
    assert restarted.preferences.fixed and snapshot(restarted) == rolled_back
    expected = (three, two, None) if cut == "after-replace" else (two, one, three)
    assert (recovered, rolled_back[0]) == (expected, expected[1])


def test_metadata_only_switch_keeps_earlier_translation_on_recovery(factory, monkeypatch):
    open_updater, source, _ = factory
    service = open_updater()
    one = change(source, 1, 1, "QA alpha")
    refresh(service)
    two = change(source, 2, 2, "QA bravo")
    refresh(service)
    three = change(source, 3, 3, "QA bravo")
    refresh(service, idle=False, download=False)
    assert snapshot(service) == (two, one, three)
    original_exists = type(service.recovery).unlink

    def interrupted_cleanup(path, *args, **kwargs):
        if path == service.recovery:
            raise Interrupted
        return original_exists(path, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(type(service.recovery), "unlink", interrupted_cleanup)
        with pytest.raises(Interrupted):
            service.install(None)
    assert snapshot(service) == (three, one, None)
    assert state(service.recovery) == two
    service.close()
    restarted = open_updater()
    observed = snapshot(restarted)
    print(f"metadata-only archive interrupted: recovered={observed}")
    assert observed == (three, one, None)


@pytest.mark.parametrize("cut", ["before-replace", "after-replace"])
def test_recovery_after_child_process_exit(factory, cut):
    open_updater, source, _ = factory
    service = open_updater()
    one = change(source, 1, 1, "QA alpha")
    refresh(service)
    two = change(source, 2, 2, "QA bravo")
    refresh(service)
    three = change(source, 3, 3, "QA charlie")
    refresh(service, idle=False)
    service.close()
    result = subprocess.run(
        [sys.executable, __file__, "--abrupt-exit", str(service.path.parent), cut],
        check=False,
        capture_output=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
        timeout=8,
    )
    assert result.returncode == 93, (result.stdout, result.stderr)
    assert state(service.recovery) == two
    recovered = open_updater()
    observed = snapshot(recovered)
    print(f"abrupt process exit {cut}: recovered={observed}")
    assert observed == ((two, one, three) if cut == "before-replace" else (three, two, None))


@pytest.mark.parametrize(
    "case",
    ["withdrawn", "erratum", "superseded", "branch", "offline", "fixed", "import", "check-failed"],
)
def test_pending_validity(factory, case):
    open_updater, source, _ = factory
    service = open_updater()
    one = change(source, 1, 1, "QA alpha")
    refresh(service)
    two = change(source, 2, 1 if case == "erratum" else 2, "QA bravo")
    refresh(service, idle=False)
    assert snapshot(service) == (one, None, two)
    expected = one
    if case in ("withdrawn", "erratum", "superseded"):
        new = (
            change(source, 3, 3, "QA charlie")
            if case == "superseded"
            else change(source, 3, 1, "QA alpha")
        )
        refresh(service, download=False, idle=False)
        assert service.remote.commit == source.commit
        assert (service.remote.version, service.remote.dialogue_blob) == (new[0], new[2])
        assert snapshot(service) == (one, None, two)
    elif case == "branch":
        online(service, branch="qa-other")
        change(source, 3, 1, "QA alpha")
        refresh(service, download=False, idle=False)
        assert service.remote.branch == "qa-other"
    elif case == "offline":
        service.configure(Preferences())
        assert not service.check(download=True)
    elif case == "fixed":
        online(service, fixed=True)
        assert not service.check(download=True)
    elif case == "import":
        service.configure(Preferences(fixed=True))
        change(source, 3, 3, "QA explicit import")
        path = service.path.with_name("fixture.json")
        path.write_bytes(source.data)
        assert service.import_file(path)
        finish(service, idle=False)
        expected = (None, "QA explicit import", None, None)
        assert state(service.pending) == expected
    else:
        source.error = WikiError("QA temporary failure")
        checked = service.remote
        refresh(service, download=False, idle=False)
        assert service.remote == checked
        assert snapshot(service) == (one, None, two)
        expected = two
    prefs = service.preferences
    finish(service)
    finish(service)
    before_restart = snapshot(service)
    service.close()
    restarted = open_updater()
    restarted.configure(prefs)
    finish(restarted)
    finish(restarted)
    after_restart = snapshot(restarted)
    print(
        f"{case}: after idle={before_restart}; restart={after_restart}; remote={restarted.remote}"
    )
    assert before_restart[0] == after_restart[0] == expected


@pytest.mark.parametrize("failure", ["rate-limited", "cancelled"])
def test_check_result_remains_visible_with_pending_candidate(factory, failure):
    open_updater, source, _ = factory
    service = open_updater()
    one = change(source, 1, 1, "QA alpha")
    refresh(service)
    two = change(source, 2, 2, "QA bravo")
    refresh(service, idle=False)
    change(source, 3, 3, "QA charlie")
    if failure == "rate-limited":
        source.error = WikiError("数据源暂时限流")
        refresh(service, download=False, idle=False)
        expected = "限流"
    else:
        source.block = True
        assert service.check(download=True) and source.hold.wait(4)
        service.cancel()
        finish(service, idle=False)
        expected = "取消"
    assert snapshot(service) == (one, None, two)
    assert service.remote.version == "2"
    print(f"{failure}: {service.message}")
    assert expected in service.message


@pytest.mark.parametrize("case", ["withdrawn", "superseded"])
def test_invalid_pending_at_first_idle_after_restart(factory, case):
    open_updater, source, _ = factory
    service = open_updater()
    one = change(source, 1, 1, "QA alpha")
    refresh(service)
    two = change(source, 2, 2, "QA bravo")
    refresh(service, idle=False)
    if case == "withdrawn":
        change(source, 3, 1, "QA alpha")
    else:
        change(source, 3, 3, "QA charlie")
    refresh(service, download=False, idle=False)
    assert snapshot(service) == (one, None, two)
    service.close()
    reopened = open_updater()
    assert reopened.remote.commit == source.commit
    finish(reopened)
    finish(reopened)
    print(f"{case}: first idle after restart={snapshot(reopened)}")
    assert state(reopened.path) == one


def test_schedule_same_day_across_midnight_and_after_24h(factory):
    open_updater, source, clock = factory
    service = open_updater()
    base = datetime(2027, 1, 2, 23, 45)
    clock[0] = base.timestamp()
    online(service, auto_check=True)
    service.maybe_check()
    assert not service.check()
    finish(service)
    initial = len(source.calls)
    for delta, additional in ((10, 0), (20, 1), (20 + 24 * 60, 2)):
        clock[0] = (base + timedelta(minutes=delta)).timestamp()
        service.maybe_check()
        finish(service)
        assert len(source.calls) == initial + additional


class Reply(BytesIO):
    def __init__(self, data, length):
        super().__init__(data)
        self.headers = {"Content-Length": str(length)}

    read1 = BytesIO.read


@pytest.mark.parametrize("fault", ["429", "timeout", "short", "disk", "truncated-tree"])
def test_transport_or_staging_failure(factory, monkeypatch, fault):
    open_updater, source, _ = factory
    service = open_updater()
    one = change(source, 1, 1, "QA alpha")
    refresh(service)
    two = change(source, 2, 2, "QA bravo")
    attempts = []

    class Opener:
        def open(self, request, *, timeout):
            attempts.append((request.full_url, timeout))
            assert timeout == 6
            if fault == "429":
                raise HTTPError(request.full_url, 429, "QA limit", {}, None)
            if fault == "timeout":
                raise TimeoutError("QA socket timeout")
            if request.full_url.endswith(DIALOGUE_FILE):
                data = source.data
                return Reply(data[:-1] if fault == "short" else data, len(data))
            data = source.bytes(request.full_url, 0)
            if fault == "truncated-tree" and "/trees/" in request.full_url:
                data = json.dumps(dict(json.loads(data), truncated=True)).encode()
            return Reply(data, len(data))

    def transport(stopped: Event):
        source(stopped)
        result = Http(stopped)
        result.opener = Opener()
        return result

    service.http_factory = transport
    replace = impl.os.replace

    def disk_failure(src, dst):
        if dst == service.pending:
            raise OSError(28, "QA simulated disk full")
        return replace(src, dst)

    with monkeypatch.context() as patch:
        if fault == "disk":
            patch.setattr(impl.os, "replace", disk_failure)
        refresh(service)
        print(f"{fault}: {service.message} ({len(attempts)} HTTP attempts)")
        assert "操作失败" in service.message
        assert snapshot(service) == (one, None, None)
        assert not any(path.is_dir() for path in service.path.parent.glob("wiki-*"))
    if fault in ("429", "timeout"):
        assert len(attempts) == (1 if fault == "429" else 3)
    service.http_factory = source
    refresh(service)
    assert snapshot(service) == (two, one, None)


if __name__ == "__main__":
    group = guard()
    option, raw_path, cut = sys.argv[1:]
    assert option == "--abrupt-exit" and cut in ("before-replace", "after-replace")
    scratch = Path(raw_path).resolve(strict=True)
    assert scratch.is_relative_to(group / "pytest")
    child = impl.LibraryUpdate(scratch / "dialogues.sqlite3")
    assert child.path.is_file() and child.pending.is_file()
    replace_file = impl.os.replace
    interrupt_pair = (
        (child.pending, child.path)
        if cut == "before-replace"
        else (child.recovery, previous_path(child.path))
    )

    def exit_at_phase(src, dst):
        if (src, dst) == interrupt_pair:
            os._exit(93)
        return replace_file(src, dst)

    impl.os.replace = exit_at_phase
    impl.activate(child.path, child.pending, child.recovery)
    child.close()
    raise AssertionError("Interruption point not reached")
