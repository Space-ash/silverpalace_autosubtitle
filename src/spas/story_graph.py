"""Compile Wiki block arrays into occurrence-scoped, directed scene graphs."""

import json
from collections import Counter, defaultdict
from dataclasses import dataclass
from enum import StrEnum

from .model import Line, Position, normalize


class Kind(StrEnum):
    LINEAR = "LINEAR"
    CHOICE = "CHOICE"
    BRANCH = "BRANCH"
    CONDITION = "CONDITION"
    LOOP = "LOOP"
    MERGE = "MERGE"
    END = "END"
    UNKNOWN = "UNKNOWN"


SCHEMA = """
CREATE TABLE story_nodes(
    task TEXT NOT NULL, scene TEXT NOT NULL, path TEXT NOT NULL, ordinal INTEGER NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('LINEAR','CHOICE','BRANCH','CONDITION','LOOP',
                                      'MERGE','END','UNKNOWN')),
    node TEXT, details TEXT NOT NULL,
    PRIMARY KEY(task,scene,path), UNIQUE(task,scene,ordinal)
) WITHOUT ROWID;
CREATE TABLE story_edges(
    task TEXT NOT NULL, scene TEXT NOT NULL, source TEXT NOT NULL, target TEXT NOT NULL,
    PRIMARY KEY(task,scene,source,target),
    FOREIGN KEY(task,scene,source) REFERENCES story_nodes(task,scene,path),
    FOREIGN KEY(task,scene,target) REFERENCES story_nodes(task,scene,path)
) WITHOUT ROWID;
"""


@dataclass(frozen=True)
class StoryNode:
    position: Position
    kind: Kind
    node: str | None
    line: Line | None
    successors: tuple[str, ...]
    details: dict


def identifier(value):
    if type(value) not in (str, int) or not str(value).strip():
        raise ValueError("缺少有效 ID")
    return str(value)


def languages(entry):
    if not isinstance(entry, dict):
        raise TypeError("多语言文本结构错误")
    values = [entry.get(lang) for lang in ("zh", "en")]
    if any(value is not None and not isinstance(value, str) for value in values):
        raise TypeError("语言字段类型错误")
    return tuple((value or "").strip() for value in values)


class Compiler:
    """Only fall through ordered blocks or explicitly structured branch exits."""

    def __init__(self, db, texts):
        self.db = db
        self.texts = texts
        self.ids = set()
        self.stats = Counter()

    def compile(self, tasks, check=None):
        for task_id, task in tasks.items():
            if check:
                check()
            task_id = identifier(task_id)
            self.stats["tasks"] += 1
            scenes = task["scenarios"]
            if not isinstance(scenes, list):
                raise TypeError("场景列表结构错误")
            counts = Counter(identifier(scene["id"]) for scene in scenes)
            self.ordinals = Counter()
            for index, scene in enumerate(scenes):
                if check:
                    check()
                scene_id = identifier(scene["id"])
                self.base = (task_id, scene_id)
                self.category = scene.get("type", "")
                self.labels = defaultdict(list)
                self.loops = []
                prefix = f"@{index}/" if counts[scene_id] > 1 else ""
                self.stats["scenes"] += 1
                self.stats["synopses"] += len(scene.get("synopses", []))
                exits = self.walk(scene["blocks"], prefix)
                self.add(prefix + "end", Kind.END, incoming=exits)
                for path, ordinal, label in self.loops:
                    targets = self.labels[label]
                    if (
                        len(targets) == 1
                        and targets[0][1] < ordinal
                        and targets[0][2] in (Kind.LINEAR, Kind.CHOICE, Kind.CONDITION)
                    ):
                        self.connect((path,), targets[0][0])
                        self.stats["resolved_loops"] += 1
                    else:
                        self.stats["unresolved_loops"] += 1
        self.stats["texts"] = len(self.ids)
        return dict(self.stats)

    def connect(self, sources, target):
        self.db.executemany(
            "INSERT INTO story_edges VALUES (?,?,?,?)",
            ((*self.base, source, target) for source in sources),
        )

    def add(self, path, kind, node=None, incoming=(), details=None):
        ordinal = self.ordinals[self.base]
        self.ordinals[self.base] += 1
        self.db.execute(
            "INSERT INTO story_nodes VALUES (?,?,?,?,?,?,?)",
            (*self.base, path, ordinal, kind, node, json.dumps(details or {}, ensure_ascii=False)),
        )
        if node is not None:
            self.labels[node].append((path, ordinal, kind))
        self.connect(incoming, path)
        return ordinal

    def walk(self, blocks, prefix, exits=(), depth=0):
        if not isinstance(blocks, list) or depth > 48:
            raise ValueError("剧情块格式错误或嵌套过深")
        previous = None
        can_exit = True
        for index, block in enumerate(blocks):
            path = f"{prefix}{index}"
            kind = block["kind"]
            self.stats[kind] += 1
            node = identifier(block["node"]) if "node" in block else None
            if kind == "line":
                exits = self.add_line(block, path, node, exits)
                if previous == "line":
                    self.stats["adjacent_lines"] += 1
            elif kind in ("choice_group", "var_branch"):
                exits = self.routes(block, kind, path, node, exits, depth)
            elif kind == "cycle_back":
                try:
                    label = identifier(block.get("target_node"))
                except ValueError:
                    label = None
                ordinal = self.add(path, Kind.LOOP, incoming=exits, details={"target_node": label})
                self.loops.append((path, ordinal, label))
                self.add_branch(path, kind, target=label)
                exits = ()
            else:
                self.add(path, Kind.UNKNOWN, node, exits, {"kind": kind})
                exits = ()
            can_exit = can_exit and bool(exits)
            previous = kind
        return exits if can_exit else ()

    def add_line(self, block, path, node, incoming):
        text_id = identifier(block["text_id"])
        if text_id not in self.ids:
            zh, en = languages(self.texts[text_id])
            self.stats["missing_zh"] += not zh
            self.stats["missing_en"] += not en
            self.ids.add(text_id)
            self.db.execute("INSERT INTO texts VALUES (?,?,?,?)", (text_id, zh, en, normalize(zh)))
        extras = block.keys() - {"kind", "node", "speaker", "text_id", "role"}
        kind = Kind.UNKNOWN if extras else Kind.LINEAR
        self.add(path, kind, node, incoming, {"fields": sorted(extras)} if extras else None)
        self.db.execute(
            "INSERT INTO occurrences VALUES (?,?,?,?,?,?,?,?)",
            (
                *self.base,
                self.category,
                node,
                path,
                block.get("role", ""),
                identifier(block["speaker"]),
                text_id,
            ),
        )
        return (path,) if kind == Kind.LINEAR else ()

    def routes(self, block, kind, path, node, incoming, depth):
        choice = kind == "choice_group"
        key = "options" if choice else "branches"
        routes = block[key]
        if not isinstance(routes, list):
            raise TypeError("分支结构错误")
        details = {
            key: value
            for key, value in block.items()
            if key not in ("kind", "node", "options", "branches")
        }
        self.add(path, Kind.CHOICE if choice else Kind.CONDITION, node, incoming, details)
        exits = []
        for index, route in enumerate(routes):
            sub = f"{path}/{index}"
            label = identifier(route["node"])
            details = {key: value for key, value in route.items() if key not in ("node", "blocks")}
            for key in ("text_id", "unlock_text_id"):
                if route.get(key) is not None:
                    details[key] = identifier(route[key])
                    details[key + "_labels"] = languages(self.texts[details[key]])
            self.add(sub, Kind.BRANCH, label, (path,), details)
            self.add_branch(sub, kind, node, label, details.get("text_id"), route.get("cond"))
            self.stats["options" if choice else "conditions"] += 1
            exits.extend(self.walk(route["blocks"], sub + "/", (sub,), depth + 1))
        if not exits:
            return ()
        merge = path + "/merge"
        self.add(merge, Kind.MERGE, incoming=exits)
        return (merge,)

    def add_branch(self, path, kind, node=None, target=None, text_id=None, condition=None):
        if condition is not None and not isinstance(condition, str):
            condition = json.dumps(condition, ensure_ascii=False)
        self.db.execute(
            "INSERT INTO branches VALUES (?,?,?,?,?,?,?,?)",
            (*self.base, path, kind, node, target, text_id, condition),
        )
