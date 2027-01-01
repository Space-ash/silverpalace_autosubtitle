"""Background staging and atomic activation of validated dialogue libraries."""

import json
import os
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import asdict, dataclass, replace
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Lock
from time import time

from .config import SCHEMA, Preferences, read_ini, write_ini
from .database import Library, backup, build, previous_path, validate
from .library_swap import (
    RECOVERY_MESSAGE,
    SwapError,
    activate,
    fixed_path,
    journal_path,
    recover_swap,
)
from .wiki import (
    DIALOGUE_FILE,
    MAX_DIALOGUE,
    Cancelled,
    Http,
    Remote,
    WikiError,
    fetch_remote,
    git_id,
    verify_blob,
)

LOCAL_CANDIDATE = "spas_local_candidate"
WAITING = "新版台词已准备，关闭英文字幕后生效。"


def library_info(path):
    if not path.is_file():
        return {}
    try:
        with closing(Library(path)) as library:
            return library.info()
    except sqlite3.Error:
        return {}


def matches_remote(info, remote):
    if remote is None or local_candidate(info):
        return False
    try:
        git_id(info.get("wiki_commit"))
    except WikiError:
        return False
    return all(
        info.get("wiki_" + field) == str(getattr(remote, field))
        for field in (
            "repository",
            "branch",
            "dialogue_blob",
            "version_blob",
            "version",
            "dialogue_size",
        )
    )


def local_candidate(info):
    return info.get(LOCAL_CANDIDATE) == "1" and not any(key.startswith("wiki_") for key in info)


def check_quality(new, old):
    count = int(new["texts"])
    if int(new.get("missing_en", 0)) > count * 0.35:
        raise WikiError("候选库缺少过多英文文本，请检查数据源。")
    if old.get("wiki_dialogue_blob") and count < int(old["texts"]) * 0.55:
        raise WikiError("候选库条数异常减少，已保留原库。")


@dataclass(frozen=True)
class UpdateResult:
    message: str
    remote: Remote | None = None
    staged: bool = False
    installed: bool = False


class LibraryUpdate:
    def __init__(self, path, *, http_factory=Http, clock=time):
        self.path = path
        self.pending = path.with_name("dialogues.pending.sqlite3")
        self.incoming = path.with_name("dialogues.incoming.sqlite3")
        self.recovery = path.with_name("dialogues.switch.sqlite3")
        self.rollback_fixed = fixed_path(self.recovery)
        self.record = path.with_name("wiki-check.ini")
        self.record_guard = path.with_name("wiki-check.pending")
        self.http_factory = http_factory
        self.clock = clock
        self.preferences = Preferences()
        self.commit_lock = Lock()
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="wiki")
        self.job = self.kind = self.cancelled = None
        self.progress = None
        self.phase = ""
        self.once_snapshot = None
        self.remote = None
        self.last_check = self.last_attempt = 0.0
        self.message = ""
        self.closed = False
        self.install_failed = False
        self.swap_blocked = False
        try:
            recover_swap(self.path, self.recovery)
        except (OSError, ValueError, sqlite3.Error):
            self.swap_blocked = True
            self.message = RECOVERY_MESSAGE
        self.pending_info = library_info(self.pending)
        self.record_unverified = self.record_guard.exists()
        self.check_was_unverified = self.record_unverified
        self.load_record()
        self.discard_incoming()

    @property
    def switching(self):
        return self.kind in ("install", "rollback")

    def load_record(self):
        try:
            values = read_ini(self.record)
            remote = Remote(**json.loads(values["remote"]))
            for identity in (remote.commit, remote.dialogue_blob, remote.version_blob):
                git_id(identity)
            checked = float(values["checked"])
            if not (
                0 < checked <= self.clock() + 86400
                and all(
                    isinstance(value, str) and value
                    for value in (remote.repository, remote.branch, remote.version)
                )
                and type(remote.dialogue_size) is int
                and 0 < remote.dialogue_size <= MAX_DIALOGUE
            ):
                raise ValueError("invalid check record")
            self.remote, self.last_check = remote, checked
        except (OSError, ValueError, TypeError, KeyError):
            self.remote = None
            self.last_check = 0.0

    def save_record(self):
        try:
            write_ini(
                self.record,
                {
                    "remote": json.dumps(asdict(self.remote), ensure_ascii=True),
                    "checked": self.last_check,
                },
            )
            self.clear_record_guard()
        except OSError:
            self.message += " 检查记录无法保存，暂停远端切换，请重新检查。"

    def clear_record_guard(self):
        self.record_guard.unlink(missing_ok=True)
        self.record_unverified = False

    def restore_record_trust(self):
        if not self.check_was_unverified:
            try:
                self.clear_record_guard()
            except OSError:
                self.message += " 检查状态无法保存，请重新检查。"

    def configure(self, prefs):
        with self.commit_lock:
            old = self.preferences
            self.preferences = prefs
            source_changed = (old.repository, old.branch) != (prefs.repository, prefs.branch)
            revoked = source_changed or (old.online and not prefs.online) or prefs.fixed
            if revoked:
                self.once_snapshot = None
        if source_changed:
            self.last_attempt = 0
        if (
            self.kind == "remote"
            and (not prefs.online or source_changed or (prefs.fixed and not old.fixed))
            or self.kind == "once"
            and revoked
        ):
            self.cancel()

    def start(self, kind, task, *args):
        if self.job or self.closed:
            return False
        self.cancelled = Event()
        self.kind = kind
        self.progress = None
        self.phase = ""
        self.job = self.pool.submit(task, self.cancelled, *args)
        return True

    def check(self, *, download=False):
        return self.begin_check(self.preferences, download=download, kind="remote")

    def check_once(self, repository, branch):
        try:
            repository = SCHEMA["repository"][1](repository)
            branch = SCHEMA["branch"][1](branch)
        except ValueError:
            self.message = "请填写有效的 GitHub 仓库及分支。"
            return False
        prefs = replace(self.preferences, online=True, repository=repository, branch=branch)
        return self.begin_check(prefs, download=True, kind="once")

    def begin_check(self, prefs, *, download, kind):
        if (
            self.job
            or self.closed
            or not prefs.online
            or (download and (prefs.fixed or self.rollback_fixed.exists()))
        ):
            return False
        self.check_was_unverified = self.record_unverified
        try:
            # An interrupted check must not resurrect trust in an older snapshot.
            self.record_guard.parent.mkdir(parents=True, exist_ok=True)
            self.record_guard.touch(exist_ok=True)
        except OSError:
            self.message = "无法保存检查状态，请检查数据目录的写入权限。"
            return False
        self.record_unverified = True
        self.once_snapshot = None
        if self.start(kind, self.stage_remote, prefs, download, self.remote):
            self.last_attempt = self.clock()
            self.message = "正在检查数据源…"
            return True
        return False

    def maybe_check(self):
        prefs = self.preferences
        now = self.clock()
        if self.job or not prefs.online or not prefs.auto_check or now - self.last_attempt < 300:
            return
        if (
            self.record_unverified
            or not self.remote
            or (self.remote.repository, self.remote.branch) != (prefs.repository, prefs.branch)
            or now - self.last_check >= 86400
            or datetime.fromtimestamp(self.last_check).date() != datetime.fromtimestamp(now).date()
        ):
            self.check(
                download=prefs.auto_download and not (prefs.fixed or self.rollback_fixed.exists())
            )

    def stage_remote(self, stopped, prefs, download, previous):
        self.phase = "正在检查数据源…"
        http = self.http_factory(stopped)
        try:
            remote = fetch_remote(http, prefs.repository, prefs.branch, previous)
        except (AttributeError, KeyError, TypeError, json.JSONDecodeError, UnicodeError) as exc:
            raise WikiError("数据源结构有变，请检查仓库或使用离线导入。") from exc
        installed = library_info(self.path)
        same_text = installed.get("wiki_dialogue_blob") == remote.dialogue_blob
        if same_text and installed.get("wiki_version_blob") == remote.version_blob:
            return UpdateResult("台词库已是当前版本。", remote)
        if same_text and not prefs.fixed:
            self.phase = "正在核对并生成版本信息…"
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with TemporaryDirectory(dir=self.path.parent, prefix="wiki-") as work:
                candidate = Path(work) / "candidate.sqlite3"
                backup(self.path, candidate)
                with closing(sqlite3.connect(candidate)) as db, db:
                    db.executemany(
                        "INSERT OR REPLACE INTO metadata VALUES (?,?)", remote.metadata().items()
                    )
                    validate(db)
                http.check()
                os.replace(candidate, self.incoming)
            return UpdateResult("版本信息已核对，等待切换。", remote, staged=True)
        if not download:
            return UpdateResult("可下载新版台词。", remote)
        if matches_remote(self.pending_info, remote):
            return UpdateResult("已准备新版台词。", remote)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=self.path.parent, prefix="wiki-") as work:
            folder = Path(work)
            source = folder / "dialogues.json"
            with source.open("w+b") as stream:
                self.phase = "正在下载台词文件…"
                http.read(
                    remote.raw_url(DIALOGUE_FILE),
                    MAX_DIALOGUE,
                    stream,
                    expected=remote.dialogue_size,
                    progress=self.download_progress,
                )
                stream.seek(0)
                self.phase = "正在校验下载文件…"
                verify_blob(stream, remote.dialogue_size, remote.dialogue_blob)
            candidate = folder / "candidate.sqlite3"
            self.phase = "正在本地生成 SQLite 台词库和剧情图…"
            stats = build(source, candidate, upstream=remote.metadata(), check=http.check)
            self.phase = "正在检查台词库完整性…"
            check_quality(stats, installed)
            http.check()
            os.replace(candidate, self.incoming)
        return UpdateResult("已验证新版台词，等待切换。", remote, staged=True)

    def download_progress(self, done, size):
        self.progress = done, size

    def import_file(self, path):
        if self.start("import", self.stage_import, path):
            self.message = "正在验证导入文件…"
            return True
        return False

    def stage_import(self, stopped, source):
        self.path.parent.mkdir(parents=True, exist_ok=True)

        def check():
            if stopped.is_set():
                raise Cancelled("已取消")

        with TemporaryDirectory(dir=self.path.parent, prefix="wiki-") as work:
            candidate = Path(work) / "candidate.sqlite3"
            self.phase = "正在本地生成并校验台词库和剧情图…"
            build(source, candidate, upstream={LOCAL_CANDIDATE: "1"}, check=check)
            check()
            os.replace(candidate, self.incoming)
        return UpdateResult("已验证导入文件，等待切换。", staged=True)

    def cancel(self):
        if self.cancelled and not self.switching:
            self.cancelled.set()

    def cancel_once(self):
        with self.commit_lock:
            self.once_snapshot = None
        if self.kind == "once":
            self.cancel()

    def install(self, _stopped):
        info = library_info(self.pending)
        if not self.can_install(info):
            raise WikiError("候选台词库尚未核实，未切换。")

        def commit(staged, path):
            with self.commit_lock:
                if not self.can_install(info):
                    raise WikiError("数据源或更新设置已变更，未切换台词库。")
                os.replace(staged, path)

        activate(
            self.path,
            self.pending,
            self.recovery,
            operation="import" if local_candidate(info) else "remote",
            commit=commit,
        )
        return UpdateResult("台词库已切换。", installed=True)

    def rollback(self):
        if self.swap_blocked:
            self.message = RECOVERY_MESSAGE
            return False
        if not previous_path(self.path).is_file():
            self.message = "没有正文不同的可用上一版台词库。"
            return False
        if not self.start("rollback", self.restore_previous):
            self.message = "有台词库操作正在进行，请稍后重试回滚。"
            return False
        self.message = "正在验证上一版台词库…"
        return True

    def restore_previous(self, _stopped):
        try:
            backup(previous_path(self.path), self.incoming)
        except (ValueError, sqlite3.DatabaseError) as exc:
            raise SwapError("上一版台词库无法通过完整性检查。") from exc
        activate(self.path, self.incoming, self.recovery, operation="rollback")
        return UpdateResult("已恢复上一版，正在保存固定设置。", installed=True)

    def acknowledge_rollback_fix(self):
        try:
            self.rollback_fixed.unlink(missing_ok=True)
        except OSError:
            self.message = "已恢复上一版，固定设置已保存。清理回滚记录失败，请重新打开 SPAS。"
            return
        self.message = "已恢复上一版，并固定当前版本。"

    def candidate_eligible(self, info):
        if not info or self.swap_blocked:
            return False
        if local_candidate(info):
            return True
        prefs = self.preferences
        return (
            not prefs.fixed
            and not self.rollback_fixed.exists()
            and not self.record_unverified
            and matches_remote(info, self.remote)
            and (
                matches_remote(info, self.once_snapshot)
                or (
                    prefs.online
                    and info.get("wiki_repository") == prefs.repository
                    and info.get("wiki_branch") == prefs.branch
                )
            )
        )

    def can_install(self, info=None):
        return not self.install_failed and self.candidate_eligible(
            self.pending_info if info is None else info
        )

    def candidate_status(self, *, running):
        if not self.pending_info or self.switching:
            return ""
        if not self.candidate_eligible(self.pending_info):
            return "待切换文件已保留。请核实更新设置并重新检查数据源，或重新导入本地文件。"
        if self.install_failed:
            return "候选台词库已保留，可以重试切换。"
        return WAITING if running else "候选台词库已核实，等待空闲切换。"

    def discard_incoming(self):
        try:
            self.incoming.unlink(missing_ok=True)
        except OSError:
            self.message += " 临时候选文件无法清理。"

    def poll(self, idle):
        installed = False
        failed = False
        if self.job and self.job.done():
            future, kind = self.job, self.kind
            self.job = self.kind = None
            self.progress = None
            self.phase = ""
            try:
                result = future.result()
                if self.cancelled.is_set():
                    raise Cancelled("已取消")
                self.message = result.message
                if result.staged:
                    os.replace(self.incoming, self.pending)
                    self.pending_info = library_info(self.pending)
                    self.install_failed = False
                if result.remote:
                    self.remote, self.last_check = result.remote, self.clock()
                    self.save_record()
                    if kind == "once" and not self.record_unverified:
                        self.once_snapshot = result.remote
                if result.staged and not idle and self.can_install():
                    self.message = WAITING
            except Cancelled:
                self.message = "已取消操作。"
                if kind in ("remote", "once"):
                    self.restore_record_trust()
            except (WikiError, ValueError, KeyError, TypeError, sqlite3.Error, OSError) as exc:
                failed = True
                reason = (
                    str(exc)
                    if isinstance(exc, (WikiError, SwapError))
                    else (
                        "无法写入数据目录，请检查磁盘和权限。"
                        if isinstance(exc, OSError)
                        else "数据格式或完整性检查失败，请检查文件。"
                    )
                )
                self.message = f"操作失败 · {reason}"
                if kind in ("install", "rollback"):
                    self.pending_info = library_info(self.pending)
                    self.swap_blocked = (
                        journal_path(self.recovery).exists() or self.recovery.exists()
                    )
                    if self.swap_blocked:
                        self.message += " " + RECOVERY_MESSAGE
                    if kind == "install":
                        self.install_failed = True
                    # A verified replacement may already be active while archival is blocked.
                    installed = self.swap_blocked
                if kind in ("remote", "once"):
                    if self.incoming.is_file():
                        self.message += " 暂停远端切换，请重新检查。"
                    else:
                        self.restore_record_trust()
            else:
                if result.installed:
                    self.pending_info = library_info(self.pending)
                    self.once_snapshot = None
                    installed = True
            if kind in ("remote", "once", "import", "rollback"):
                self.discard_incoming()
            self.cancelled = None
        if not self.job and idle and self.can_install() and not failed:
            self.start("install", self.install)
        return installed

    def close(self):
        self.closed = True
        self.cancel()
        self.pool.shutdown(wait=True, cancel_futures=True)
        if self.job and self.job.cancelled():
            if self.kind in ("remote", "once"):
                self.restore_record_trust()
            self.job = self.kind = self.cancelled = None
        self.poll(False)
