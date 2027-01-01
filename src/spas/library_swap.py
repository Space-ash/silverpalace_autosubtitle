"""Recoverably replace a validated dialogue database and preserve its rollback target."""

import json
import os
import sqlite3
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256

from .config import read_ini, write_ini
from .database import backup, connect_readonly, previous_path, validate


class SwapError(ValueError):
    pass


RECOVERY_MESSAGE = (
    "上次切换的状态无法确认，已保留台词库和备份。请备份数据目录后核对各库，再重新打开 SPAS。"
)


@dataclass(frozen=True)
class Identity:
    database: str
    content: str


def identify(path):
    """Identify the logical database, including metadata, across SQLite backup copies."""
    with closing(connect_readonly(path)) as db:
        validate(db)
        if db.execute(
            "SELECT COUNT(*) FROM metadata WHERE key IN ('texts','tasks')"
        ).fetchone() != (2,):
            raise ValueError("台词库缺少统计信息")
        database, content = sha256(), sha256()
        schema = f"{db.execute('PRAGMA user_version').fetchone()[0]}\n".encode()
        database.update(schema)
        content.update(schema)
        for line in db.iterdump():
            record = (line + "\n").encode()
            database.update(record)
            if not line.startswith('INSERT INTO "metadata" VALUES('):
                content.update(record)
        return Identity(database.hexdigest(), content.hexdigest())


def available_identity(path):
    if not path.is_file():
        return None
    try:
        return identify(path)
    except ValueError:
        return None
    except sqlite3.DatabaseError as exc:
        if getattr(exc, "sqlite_errorcode", 0) & 255 in (
            sqlite3.SQLITE_CORRUPT,
            sqlite3.SQLITE_NOTADB,
            sqlite3.SQLITE_ERROR,  # schema or tables missing
        ):
            return None
        raise


@dataclass(frozen=True)
class Switch:
    phase: str
    operation: str
    original: str | None
    target: str
    archive: bool


def journal_path(recovery):
    return recovery.with_suffix(".ini")


def fixed_path(recovery):
    return recovery.with_name("dialogues.rollback-fixed.ini")


def recover_swap(path, recovery):
    journal = journal_path(recovery)
    if not journal.exists():
        if recovery.is_file():
            recover_legacy(path, recovery)
        return

    try:
        switch = Switch(**json.loads(read_ini(journal)["switch"]))
        if (
            switch.phase != "prepared"
            or switch.operation not in ("install", "remote", "metadata", "import", "rollback")
            or type(switch.archive) is not bool
            or not valid_digest(switch.target)
            or (switch.original is not None and not valid_digest(switch.original))
            or switch.original == switch.target
            or (switch.archive and not switch.original)
        ):
            raise ValueError("invalid switch record")
    except (KeyError, TypeError, ValueError) as exc:
        raise SwapError(RECOVERY_MESSAGE) from exc

    current = available_identity(path)
    current_id = current.database if current else None
    restore = recovery.is_file()
    if restore and identify(recovery).database != switch.original:
        raise SwapError(RECOVERY_MESSAGE)
    if current_id == switch.target:
        if switch.operation == "rollback":
            write_ini(fixed_path(recovery), {"restored": switch.target})
        if switch.archive:
            previous = previous_path(path)
            if restore:
                os.replace(recovery, previous)
            elif (identity := available_identity(previous)) is None or (
                identity.database != switch.original
            ):
                raise SwapError(RECOVERY_MESSAGE)
        elif restore:
            recovery.unlink()
    elif current_id == switch.original:
        if restore:
            recovery.unlink()
    elif current is None and restore:
        os.replace(recovery, path)
    else:
        raise SwapError(RECOVERY_MESSAGE)
    journal.unlink()
    return current_id == switch.target


def valid_digest(value):
    return (
        isinstance(value, str)
        and len(value) == 64
        and all(char in "0123456789abcdef" for char in value)
    )


def recover_legacy(path, recovery):
    saved = identify(recovery)
    current = available_identity(path)
    if current is None:
        os.replace(recovery, path)
    elif current.content == saved.content:
        # RC.1 cannot distinguish pre-swap from metadata-only swaps. Both keep previous.
        recovery.unlink()
    else:
        # A legacy rollback and a forward install leave the same filenames here.
        raise SwapError(RECOVERY_MESSAGE)


def activate(path, staged, recovery, *, keep_previous=False, operation="install", commit=None):
    recover_swap(path, recovery)
    target = identify(staged)
    current = available_identity(path)
    same_content = bool(current and current.content == target.content)
    if operation == "rollback" and same_content:
        raise SwapError("没有正文不同的可用上一版台词库。")
    if current and current.database == target.database:
        staged.unlink()
        return
    if current:
        backup(path, recovery)
    if same_content and operation == "remote":
        operation = "metadata"
    switch = Switch(
        "prepared",
        operation,
        current.database if current else None,
        target.database,
        bool(current and not same_content and not keep_previous and operation != "rollback"),
    )
    write_ini(journal_path(recovery), {"switch": json.dumps(asdict(switch), ensure_ascii=True)})
    try:
        (commit or os.replace)(staged, path)
    except (OSError, ValueError):
        recover_swap(path, recovery)
        raise
    if not recover_swap(path, recovery):
        raise SwapError("切换后未能核实目标台词库，已保全可用副本。")
