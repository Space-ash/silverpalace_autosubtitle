import json
from contextlib import closing

import pytest

from spas.database import Library, build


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
