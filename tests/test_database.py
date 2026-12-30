import json
import sqlite3
from contextlib import closing

import pytest

from spas.database import DB_VERSION, Library, build, rollback
from spas.story_graph import Kind


def line(node, tid, speaker=1):
    return {"kind": "line", "node": node, "speaker": speaker, "text_id": tid, "role": "dialog"}


def fixture():
    options = [
        {"node": 3, "text_id": 3, "blocks": [line(4, 2), {"kind": "cycle_back", "target_node": 1}]}
    ]
    branches = [{"node": 6, "cond": "A", "blocks": [line(7, 1)]}]
    blocks = [
        line(1, 1),
        {"kind": "choice_group", "node": 2, "options": options},
        {"kind": "var_branch", "node": 5, "branches": branches},
    ]
    return {
        "_meta": {"schema_version": "1.0"},
        "speakers": {"1": {"zh": "小禾", "en": "禾"}},
        "texts": {
            "1": {"zh": "今晚的月亮很美。", "en": "The moon is beautiful tonight."},
            "2": {"zh": "我们明天再见。", "en": "See you tomorrow."},
            "3": {"zh": "虚构选项", "en": "An option"},
            "4": {"zh": "虚构梗概", "en": "Synopsis"},
        },
        "tasks": {"1": {"scenarios": [{"id": 10, "type": "A", "synopses": [4], "blocks": blocks}]}},
    }


def test_nested_lines_and_atomic_rejection(tmp_path):
    data = fixture()
    source = tmp_path / "测试.json"
    path = tmp_path / "库.sqlite3"
    source.write_text(json.dumps(data), encoding="utf8")
    stats = build(source, path)
    assert (
        stats["line"],
        stats["texts"],
        stats["options"],
        stats["cycle_back"],
        stats["conditions"],
    ) == (3, 2, 1, 1, 1)
    with closing(Library(path)) as lib:
        assert len(lib.find("今晚的月亮很美")) == 2
        assert not lib.find("虚构选项") and not lib.find("虚构梗概")
        assert lib.info()["texts"] == "2"
    original = path.read_bytes()
    invalid = [
        {**data, "tasks": {}},
        {**data, "speakers": {}},
        {**data, "texts": {}},
        {**data, "_meta": {"schema_version": "2"}},
    ]
    for candidate in invalid:
        source.write_text(json.dumps(candidate), encoding="utf8")
        with pytest.raises(ValueError):
            build(source, path)
    for raw in ("{", '{"x":1,"x":2}'):
        source.write_text(raw, encoding="utf8")
        with pytest.raises(ValueError):
            build(source, path)
    assert path.read_bytes() == original
    assert not list(tmp_path.glob("*.part"))


def test_story_edges_and_positions_preserve_block_order(tmp_path):
    data = fixture()
    blocks = data["tasks"]["1"]["scenarios"][0]["blocks"]
    blocks[1]["options"].append({"node": 13, "text_id": 3, "blocks": []})
    blocks.extend(line(90 - i, 2) for i in range(9))
    blocks.extend([{"kind": "external_jump", "node": 30}, line(46, 1)])
    source, path = tmp_path / "fixture.json", tmp_path / "dialogue.sqlite3"
    source.write_text(json.dumps(data), encoding="utf8")
    stats = build(source, path)
    assert stats["adjacent_lines"] == 8 and stats["resolved_loops"] == 1
    with closing(Library(path)) as library:
        assert library.version == DB_VERSION
        scene = library.load_scene("1", "10")
        assert scene["0"].successors == ("1",)
        assert scene["1"].kind == Kind.CHOICE and scene["1"].successors == ("1/0", "1/1")
        assert scene["1/0/1"].kind == Kind.LOOP and scene["1/0/1"].successors == ("0",)
        assert scene["1/1"].successors == ("1/merge",)
        assert scene["1/merge"].successors == ("2",)
        assert scene["2"].kind == Kind.CONDITION
        assert scene["2/0"].details["cond"] == "A"
        assert scene["2/0/0"].successors == ("2/merge",)
        assert scene["9"].successors == ("10",)
        assert scene["12"].kind == Kind.UNKNOWN and not scene["12"].successors
        assert scene["13"].successors == ("end",) and scene["end"].kind == Kind.END
        assert list(scene).index("9") < list(scene).index("10")
        assert {line.position.path for line in library.find("今晚的月亮很美")} == {
            "0",
            "2/0/0",
            "13",
        }


def test_ambiguous_cycles_and_duplicate_scene_entries_are_isolated(tmp_path):
    data = fixture()
    scenes = data["tasks"]["1"]["scenarios"]
    scenes[0]["blocks"] = [line(1, 1), line(1, 2), {"kind": "cycle_back", "target_node": 1}]
    scenes.append({"id": 10, "blocks": [line(1, 1)]})
    source, path = tmp_path / "fixture.json", tmp_path / "dialogue.sqlite3"
    source.write_text(json.dumps(data), encoding="utf8")
    assert build(source, path)["unresolved_loops"] == 1
    with closing(Library(path)) as library:
        scene = library.load_scene("1", "10")
        assert scene["@0/2"].kind == Kind.LOOP and not scene["@0/2"].successors
        assert scene["@1/0"].successors == ("@1/end",)


def test_legacy_library_stays_readable_and_can_be_restored_after_upgrade(tmp_path):
    source, path = tmp_path / "fixture.json", tmp_path / "dialogue.sqlite3"
    source.write_text(json.dumps(fixture()), encoding="utf8")
    build(source, path)
    with closing(sqlite3.connect(path)) as db:
        db.executescript("DROP TABLE story_edges; DROP TABLE story_nodes; PRAGMA user_version=0;")
    with closing(Library(path)) as legacy:
        assert len(legacy.find("今晚的月亮很美")) == 2
        assert not legacy.load_scene("1", "10")
    build(source, path)
    rollback(path)
    with closing(Library(path)) as restored:
        assert restored.version == 0 and len(restored.find("今晚的月亮很美")) == 2
