"""Fixed, network-free dialogue update scenarios for the packaged self-check."""

import json
from concurrent.futures import wait
from contextlib import closing
from dataclasses import replace
from hashlib import sha1

from . import DISPLAY_VERSION
from .config import Config, Preferences
from .database import connect_readonly, previous_path, validate
from .library_swap import activate
from .library_update import LibraryUpdate
from .wiki import DIALOGUE_FILE, VERSION_FILE, Cancelled, WikiError


def blob(data):
    return sha1(f"blob {len(data)}\0".encode() + data, usedforsecurity=False).hexdigest()


class FixtureSource:
    def __init__(self):
        self.limited = False

    def set(self, number, version, text):
        self.commit = f"{number:040x}"
        self.tree = f"{number + 100:040x}"
        self.files = {
            VERSION_FILE: json.dumps({"version": version}).encode(),
            DIALOGUE_FILE: json.dumps(
                {
                    "_meta": {"schema_version": "1.0"},
                    "speakers": {"1": {"zh": "小禾", "en": "He"}},
                    "texts": {"1": {"zh": "今晚的月亮很美。", "en": text}},
                    "tasks": {
                        "1": {
                            "scenarios": [
                                {
                                    "id": 1,
                                    "type": "A",
                                    "blocks": [
                                        {
                                            "kind": "line",
                                            "node": 1,
                                            "speaker": 1,
                                            "text_id": 1,
                                            "role": "dialog",
                                        }
                                    ],
                                }
                            ]
                        }
                    },
                }
            ).encode(),
        }

    def __call__(self, stopped):
        self.stopped = stopped
        return self

    def check(self):
        if self.stopped.is_set():
            raise Cancelled("已取消")
        if self.limited:
            raise WikiError("数据源暂时限流。")

    def bytes(self, url, limit):
        self.check()
        if "/commits/" in url:
            data = json.dumps({"sha": self.commit, "commit": {"tree": {"sha": self.tree}}}).encode()
        elif "/trees/" in url:
            data = json.dumps(
                {
                    "tree": [
                        {
                            "path": name,
                            "type": "blob",
                            "mode": "100644",
                            "sha": blob(body),
                            "size": len(body),
                        }
                        for name, body in self.files.items()
                    ]
                }
            ).encode()
        else:
            assert url.endswith(f"/{self.commit}/{VERSION_FILE}")
            data = self.files[VERSION_FILE]
        assert len(data) <= limit
        return data

    def read(self, url, limit, stream, *, expected, progress):
        self.check()
        assert url.endswith(f"/{self.commit}/{DIALOGUE_FILE}")
        data = self.files[DIALOGUE_FILE]
        assert len(data) == expected <= limit
        stream.write(data)
        progress(expected, expected)


class Interrupted(RuntimeError):
    pass


def finish(updater, *, idle=True):
    for _ in range(4):
        if updater.job:
            # poll reports application errors, including rate limiting.
            done, _ = wait([updater.job], timeout=8)
            assert done
        updater.poll(idle)
        if not updater.job:
            return
    raise AssertionError("Update self-check did not reach idle")


def content(path):
    with closing(connect_readonly(path)) as db:
        validate(db)
        fields = dict(db.execute("SELECT key,value FROM metadata"))
        (text,) = db.execute("SELECT en FROM texts WHERE id='1'").fetchone()
        return (
            fields["wiki_version"],
            text,
            fields["wiki_dialogue_blob"],
            fields["wiki_version_blob"],
        )


def run(root, *, frozen):
    source = FixtureSource()
    path = root / "dialogues.sqlite3"
    config = Config(root / "config.ini")
    assert config.save(replace(Preferences(), online=True))

    def updater():
        result = LibraryUpdate(path, http_factory=source)
        result.configure(Config(config.path).saved)
        return result

    def interrupted(*_):
        raise Interrupted

    with closing(updater()) as library:
        source.set(1, "1", "Self-check alpha")
        assert library.check(download=True)
        finish(library)
        one = content(path)
        source.set(2, "2", "Self-check bravo")
        assert library.check(download=True)
        finish(library)
        two = content(path)
        source.set(3, "3", "Self-check charlie")
        assert library.check(download=True)
        finish(library, idle=False)
        try:
            activate(path, library.pending, library.recovery, commit=interrupted)
        except Interrupted:
            pass
        else:
            raise AssertionError("Fixed pre-replacement stop point was not reached")

    with closing(updater()) as library:
        assert content(path) == two and content(previous_path(path)) == one
        assert content(library.pending)[:2] == ("3", "Self-check charlie")
        assert library.rollback()
        finish(library, idle=False)
        assert content(path) == one and library.rollback_fixed.is_file()
        assert config.save(replace(config.saved, fixed=True))
        library.configure(config.saved)
        library.acknowledge_rollback_fix()
        assert Config(config.path).saved.fixed
        assert config.save(replace(config.saved, fixed=False))
        library.configure(config.saved)
        source.set(4, "1", "Self-check alpha")
        assert library.check()
        finish(library, idle=False)
        assert not library.can_install()

    with closing(updater()) as library:
        finish(library)
        assert content(path) == one and not library.can_install()
        source.set(5, "3", "Self-check charlie")
        assert library.check(download=True)
        finish(library, idle=False)
        pending = content(library.pending)
        checked = library.last_check
        source.limited = True
        assert library.check()
        finish(library, idle=False)
        assert "限流" in library.message and "生效" in library.candidate_status(running=True)
        assert content(path) == one and content(library.pending) == pending
        assert library.last_check == checked and library.can_install()

    return {
        "ok": True,
        "mode": "updates",
        "frozen": frozen,
        "version": DISPLAY_VERSION,
        "recovery": True,
        "rollback": True,
        "withdrawal_after_restart": True,
        "limit_keeps_candidate_and_status": True,
    }
