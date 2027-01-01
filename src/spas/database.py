"""Offline SilverPalaceWiki 1.0 import. Each consumer owns its SQLite connection."""

import argparse
import hashlib
import json
import os
import sqlite3
import tempfile
from collections import defaultdict
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .model import Line, Position
from .story_graph import SCHEMA as GRAPH_SCHEMA
from .story_graph import Compiler, Kind, StoryNode, identifier, languages

DB_VERSION = 1


def default_path():
    return Path(os.environ["LOCALAPPDATA"]) / "SilverPalaceAutoSubtitle" / "dialogues.sqlite3"


SCHEMA = """
CREATE TABLE metadata(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE speakers(id TEXT PRIMARY KEY, zh TEXT NOT NULL, en TEXT NOT NULL);
CREATE TABLE texts(id TEXT PRIMARY KEY, zh TEXT NOT NULL, en TEXT NOT NULL, norm TEXT NOT NULL);
CREATE INDEX by_norm ON texts(norm);
CREATE TABLE occurrences(task TEXT, scene TEXT, category TEXT, node TEXT, path TEXT,
                         role TEXT, speaker TEXT REFERENCES speakers, text_id TEXT REFERENCES texts);
CREATE INDEX by_text ON occurrences(text_id);
CREATE UNIQUE INDEX occurrence_position ON occurrences(task,scene,path);
CREATE TABLE branches(task TEXT, scene TEXT, path TEXT, kind TEXT, node TEXT,
                      target TEXT, text_id TEXT, condition TEXT);
"""


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("JSON 含重复字段或 ID")
        result[key] = value
    return result


def populate(db, data, check=None):
    if data["_meta"]["schema_version"] != "1.0":
        raise ValueError("不支持的 Wiki 结构版本")
    for key, person in data["speakers"].items():
        zh, en = languages({} if person is None else person)
        db.execute("INSERT INTO speakers VALUES (?,?,?)", (identifier(key), zh, en))
    stats = Compiler(db, data["texts"]).compile(data["tasks"], check=check)
    if not db.execute("SELECT 1 FROM texts WHERE norm<>'' AND en<>'' LIMIT 1").fetchone():
        raise ValueError("没有可用的中英对白")
    return stats


def build(source, destination=None, *, upstream=None, check=None):
    destination = destination or default_path()
    if source.resolve() in (destination.resolve(), previous_path(destination).resolve()):
        raise ValueError("源文件不能覆盖数据库或其备份")
    with source.open("rb") as stream:
        raw = stream.read(64 * 1024**2 + 1)
    if len(raw) > 64 * 1024**2:
        raise ValueError("文件超过 64 MiB")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    if check:
        check()
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=destination.parent, suffix=".part")
    os.close(fd)
    try:
        with closing(sqlite3.connect(temp)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(SCHEMA + GRAPH_SCHEMA)
            db.execute(f"PRAGMA user_version={DB_VERSION}")
            try:
                stats = populate(db, data, check)
            except (KeyError, TypeError, AttributeError, sqlite3.IntegrityError) as exc:
                raise ValueError("无效的剧情结构、说话人或文本引用") from exc
            metadata = dict(
                stats,
                source="SilverPalaceWiki",
                schema="1.0",
                sha256=hashlib.sha256(raw).hexdigest(),
                imported=datetime.now(UTC).isoformat(),
            )
            if upstream:
                metadata.update(upstream)
            db.executemany("INSERT INTO metadata VALUES (?,?)", metadata.items())
            db.commit()
            validate(db)
        if check:
            check()
        if destination.is_file():
            backup(destination, previous_path(destination), skip_invalid=True)
        os.replace(temp, destination)
        return stats
    finally:
        Path(temp).unlink(missing_ok=True)


def connect_readonly(path):
    return sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)


def validate(db):
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if version not in (0, DB_VERSION):
        raise ValueError("不支持的台词库版本")
    if (
        db.execute("PRAGMA integrity_check").fetchone() != ("ok",)
        or db.execute("PRAGMA foreign_key_check").fetchone() is not None
        or not db.execute("SELECT 1 FROM texts WHERE norm<>'' AND en<>'' LIMIT 1").fetchone()
    ):
        raise ValueError("台词库完整性检查失败")
    if (
        version
        and db.execute(
            """
        SELECT 1 FROM occurrences o LEFT JOIN story_nodes n USING(task,scene,path)
        WHERE n.path IS NULL OR n.kind NOT IN ('LINEAR','UNKNOWN')
        UNION ALL
        SELECT 1 FROM story_nodes n LEFT JOIN occurrences o USING(task,scene,path)
        WHERE n.kind='LINEAR' AND o.path IS NULL
        UNION ALL
        SELECT 1 FROM story_edges e
        JOIN story_nodes a ON (e.task,e.scene,e.source)=(a.task,a.scene,a.path)
        JOIN story_nodes b ON (e.task,e.scene,e.target)=(b.task,b.scene,b.path)
        WHERE (a.kind='LOOP' AND b.ordinal>=a.ordinal)
           OR (a.kind<>'LOOP' AND b.ordinal<=a.ordinal)
           OR a.kind='END'
        LIMIT 1
        """
        ).fetchone()
    ):
        raise ValueError("剧情关系完整性检查失败")


def previous_path(path):
    return path.with_name(path.stem + ".previous" + path.suffix)


def backup(source, destination, *, skip_invalid=False):
    fd, temp = tempfile.mkstemp(dir=destination.parent, suffix=".part")
    os.close(fd)
    try:
        with closing(connect_readonly(source)) as current, closing(sqlite3.connect(temp)) as copy:
            if skip_invalid:
                try:
                    validate(current)
                except (sqlite3.DatabaseError, ValueError):
                    return
            current.backup(copy)
            validate(copy)
        os.replace(temp, destination)
    finally:
        Path(temp).unlink(missing_ok=True)


def rollback(destination=None):
    destination = destination or default_path()
    backup(previous_path(destination), destination)


class Library:
    def __init__(self, path):
        self.db = connect_readonly(path)
        try:
            self.version = self.db.execute("PRAGMA user_version").fetchone()[0]
        except sqlite3.Error:
            self.db.close()
            raise
        self._keys = None

    def info(self):
        return dict(self.db.execute("SELECT key,value FROM metadata"))

    def find(self, key):
        rows = self.db.execute(
            """
            SELECT t.id,t.zh,t.en,s.zh,o.scene,o.task,o.path,o.speaker
            FROM texts t JOIN occurrences o ON o.text_id=t.id
            JOIN speakers s ON o.speaker=s.id WHERE t.norm=?""",
            (key,),
        )
        return [
            Line(tid, zh, en, speaker, scene, Position(task, scene, path), speaker_id)
            for tid, zh, en, speaker, scene, task, path, speaker_id in rows
        ]

    def load_scene(self, task, scene):
        if self.version != DB_VERSION:
            return {}
        edges = defaultdict(list)
        for source, target in self.db.execute(
            """
            SELECT e.source,e.target FROM story_edges e JOIN story_nodes n
            ON (e.task,e.scene,e.target)=(n.task,n.scene,n.path)
            WHERE e.task=? AND e.scene=? ORDER BY n.ordinal
            """,
            (task, scene),
        ):
            edges[source].append(target)
        rows = self.db.execute(
            """
            SELECT n.path,n.kind,n.node,n.details,t.id,t.zh,t.en,s.zh,o.speaker
            FROM story_nodes n LEFT JOIN occurrences o USING(task,scene,path)
            LEFT JOIN texts t ON o.text_id=t.id LEFT JOIN speakers s ON o.speaker=s.id
            WHERE n.task=? AND n.scene=? ORDER BY n.ordinal
            """,
            (task, scene),
        )
        nodes = {}
        for path, kind, node, details, tid, zh, en, speaker, speaker_id in rows:
            position = Position(task, scene, path)
            line = (
                Line(tid, zh, en, speaker, scene, position, speaker_id) if tid is not None else None
            )
            nodes[path] = StoryNode(
                position, Kind(kind), node, line, tuple(edges[path]), json.loads(details)
            )
        return nodes

    def keys(self):
        if self._keys is None:
            self._keys = [
                r[0]
                for r in self.db.execute(
                    "SELECT DISTINCT norm FROM texts WHERE norm<>'' AND instr(norm,'{')=0 AND instr(norm,'<')=0"
                )
            ]
        return self._keys

    def templates(self):
        rows = self.db.execute(
            "SELECT DISTINCT norm FROM texts WHERE instr(norm,'{')>0 OR instr(norm,'<')>0"
        )
        return [item for row in rows for item in self.find(row[0])]

    def close(self):
        self.db.close()


def main():
    parser = argparse.ArgumentParser(description="离线构建或回退 SilverPalaceWiki 台词库")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--source", type=Path)
    action.add_argument("--rollback", action="store_true")
    parser.add_argument("--destination", type=Path, default=default_path())
    args = parser.parse_args()
    if args.rollback:
        rollback(args.destination)
    else:
        stats = build(args.source, args.destination)
        print(json.dumps(stats, ensure_ascii=False, sort_keys=True))


if __name__ == "__main__":
    main()
