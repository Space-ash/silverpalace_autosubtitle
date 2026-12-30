"""Offline SilverPalaceWiki 1.0 import. Each consumer owns its SQLite connection."""

import hashlib
import json
import os
import sqlite3
import tempfile
from collections import Counter
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

from .model import Line, normalize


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


def identifier(value):
    if type(value) not in (str, int) or not str(value).strip():
        raise ValueError("缺少有效 ID")
    return str(value)


def languages(entry):
    if not isinstance(entry, dict):
        raise TypeError("多语言文本结构错误")

    def get(lang):
        value = entry.get(lang)
        if value is None:
            return ""
        if not isinstance(value, str):
            raise TypeError("语言字段类型错误")
        return value.strip()

    return get("zh"), get("en")


def populate(db, data):
    if data["_meta"]["schema_version"] != "1.0":
        raise ValueError("不支持的 Wiki 结构版本")
    texts = data["texts"]
    speakers = data["speakers"]
    stats = Counter()
    for key, person in speakers.items():
        zh, en = languages({} if person is None else person)
        db.execute("INSERT INTO speakers VALUES (?,?,?)", (identifier(key), zh, en))
    ids = set()

    def walk(blocks, base, prefix="", depth=0):
        if not isinstance(blocks, list) or depth > 48:
            raise ValueError("剧情块格式错误或嵌套过深")
        for index, block in enumerate(blocks):
            path = f"{prefix}{index}"
            kind = block["kind"]
            stats[kind] += 1
            if kind == "cycle_back":
                db.execute(
                    "INSERT INTO branches VALUES (?,?,?,?,?,?,?,?)",
                    (*base[:2], path, kind, None, identifier(block["target_node"]), None, None),
                )
                continue
            node = identifier(block["node"])
            if kind == "line":
                tid = identifier(block["text_id"])
                if tid not in ids:
                    zh, en = languages(texts[tid])
                    stats["missing_zh"] += not zh
                    stats["missing_en"] += not en
                    ids.add(tid)
                    db.execute("INSERT INTO texts VALUES (?,?,?,?)", (tid, zh, en, normalize(zh)))
                db.execute(
                    "INSERT INTO occurrences VALUES (?,?,?,?,?,?,?,?)",
                    (*base, node, path, block.get("role", ""), identifier(block["speaker"]), tid),
                )
            elif kind in ("choice_group", "var_branch"):
                children = block["options" if kind == "choice_group" else "branches"]
                if not isinstance(children, list):
                    raise ValueError("分支结构错误")
                for i, route in enumerate(children):
                    sub = f"{path}/{i}"
                    ref = route.get("text_id")
                    if ref is not None and identifier(ref) not in texts:
                        raise ValueError("选项引用缺失")
                    stats["options" if kind == "choice_group" else "conditions"] += 1
                    db.execute(
                        "INSERT INTO branches VALUES (?,?,?,?,?,?,?,?)",
                        (
                            *base[:2],
                            sub,
                            kind,
                            node,
                            identifier(route["node"]),
                            ref,
                            route.get("cond"),
                        ),
                    )
                    walk(route["blocks"], base, sub + "/", depth + 1)
            else:
                raise ValueError("未知剧情块类型")

    for tid, task in data["tasks"].items():
        stats["tasks"] += 1
        for scene in task["scenarios"]:
            stats["scenes"] += 1
            stats["synopses"] += len(scene.get("synopses", []))
            walk(scene["blocks"], (identifier(tid), identifier(scene["id"]), scene.get("type", "")))
    stats["texts"] = len(ids)
    if not db.execute("SELECT 1 FROM texts WHERE norm<>'' AND en<>'' LIMIT 1").fetchone():
        raise ValueError("没有可用的中英对白")
    return dict(stats)


def build(source, destination=None):
    destination = destination or default_path()
    if source.resolve() == destination.resolve():
        raise ValueError("源文件和数据库不能相同")
    with source.open("rb") as stream:
        raw = stream.read(64 * 1024**2 + 1)
    if len(raw) > 64 * 1024**2:
        raise ValueError("文件超过 64 MiB")
    data = json.loads(raw.decode("utf-8-sig"), object_pairs_hook=unique)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(dir=destination.parent, suffix=".part")
    os.close(fd)
    try:
        with closing(sqlite3.connect(temp)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            db.executescript(SCHEMA)
            try:
                stats = populate(db, data)
            except (KeyError, TypeError, AttributeError, sqlite3.IntegrityError) as exc:
                raise ValueError("无效的剧情结构、说话人或文本引用") from exc
            metadata = dict(
                stats,
                source="SilverPalaceWiki",
                schema="1.0",
                sha256=hashlib.sha256(raw).hexdigest(),
                imported=datetime.now(UTC).isoformat(),
            )
            db.executemany("INSERT INTO metadata VALUES (?,?)", metadata.items())
            db.commit()
            if db.execute("PRAGMA integrity_check").fetchone() != ("ok",):
                raise ValueError("SQLite 完整性检查失败")
        os.replace(temp, destination)
        return stats
    finally:
        Path(temp).unlink(missing_ok=True)


class Library:
    def __init__(self, path):
        self.db = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        self._keys = None

    def info(self):
        return dict(self.db.execute("SELECT key,value FROM metadata"))

    def find(self, key):
        rows = self.db.execute(
            """
            SELECT t.id,t.zh,t.en,s.zh,o.scene FROM texts t JOIN occurrences o ON o.text_id=t.id
            JOIN speakers s ON o.speaker=s.id WHERE t.norm=?""",
            (key,),
        )
        return [Line(*row) for row in rows]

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
