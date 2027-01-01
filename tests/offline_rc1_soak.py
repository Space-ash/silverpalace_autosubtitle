"""Exercise the desktop and worker with synthetic frames for real elapsed time."""

import argparse
import gc
import json
import os
import sys
import threading
from contextlib import closing
from dataclasses import replace
from itertools import cycle
from pathlib import Path
from time import perf_counter, sleep

import psutil
from benchmark_phase2b import game_frame
from PySide6.QtCore import QCoreApplication, QEvent
from PySide6.QtWidgets import QApplication
from test_library_update import Source, finish, online

from spas import app, controls, overlay, service, worker
from spas.config import Config
from spas.database import connect_readonly
from spas.desktop import Instance
from spas.game import Window
from spas.geometry import Rect, Target
from spas.library_update import library_info
from spas.ocr import warmup
from spas.service import Mode

TEXTS = ("今晚的月亮很美。", "我们明天再见。")
EXPECTED = ("The moon is beautiful tonight.", "See you tomorrow.")
REVISED = ("The moon looks lovely tonight.", EXPECTED[1])
WITHDRAWN = "This withdrawn translation should never appear."


def emit(**data):
    print(json.dumps(data, ensure_ascii=True), flush=True)


def main(seconds, cycle_seconds, *, content_updates=False):
    assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
    root = Path(os.environ["LOCALAPPDATA"]) / "SilverPalaceAutoSubtitle"
    root.mkdir()
    qt = QApplication([])
    assert qt.platformName() == "offscreen"
    qt.setQuitOnLastWindowClosed(False)
    errors = []
    original_hook = sys.excepthook

    def report_exception(kind, exc, traceback):
        errors.append(repr(exc))
        original_hook(kind, exc, traceback)

    sys.excepthook = report_exception
    target = Target(101, 102, *(Rect(0, 0, 1920, 1080),) * 3, "QA synthetic", 96)
    window = Window("qa-fixture.exe", "QA synthetic", (target.hwnd, target.pid))
    config = Config()
    assert config.save(replace(config.saved, online=True))
    crop = config.saved.crop(target.client)
    images = [
        game_frame(target.client, text, stage=stage, bright=index == 1)[
            crop.y : crop.y + crop.h, crop.x : crop.x + crop.w
        ].copy()
        for index, (text, stage) in enumerate(
            [(TEXTS[0], "complete"), (TEXTS[1], "complete"), ("", "blank")]
        )
    ]
    counts = dict.fromkeys(
        (
            "cycle",
            "start",
            "stop",
            "pause_resume",
            "render",
            "update",
            "withdrawal",
            "rollback",
            "camera_open",
            "camera_close",
        ),
        0,
    )
    cursor, focused, showing = 0, True, False
    seen, previous, stable = set(), None, None
    active_dialogue = EXPECTED
    delays = []
    phase_at = perf_counter()
    clears = 0
    wrong = 0

    class Camera:
        def __init__(self, *_):
            counts["camera_open"] += 1

        def read(self):
            return images[cursor]

        def close(self):
            counts["camera_close"] += 1

    def show(*_):
        nonlocal showing
        showing = True

    def hide(*_):
        nonlocal showing
        showing = False

    original_display = overlay.Overlay.display

    def measured_display(layer, layout, text, **kwargs):
        nonlocal clears, previous, stable, wrong
        ok = original_display(layer, layout, text, **kwargs)
        if text != previous:
            if not text and stable == cursor and previous == active_dialogue[cursor]:
                clears += 1
            previous = text
        if text:
            seen.add(text)
            if (
                cursor < len(active_dialogue)
                and stable != cursor
                and text == active_dialogue[cursor]
            ):
                stable = cursor
                delays.append(round((perf_counter() - phase_at) * 1000, 2))
            if (
                layer.presentation
                and cursor < len(active_dialogue)
                and text != active_dialogue[cursor]
            ):
                wrong += int(stable == cursor or perf_counter() - phase_at > 0.25)
        return ok

    def submit(_hwnd, _box, frame):
        assert not frame.isNull()
        counts["render"] += 1

    app.list_windows = lambda: [window]
    app.window_exists = lambda identity: identity == window.identity
    service.foreground = worker.foreground = lambda identity: (
        target if focused and identity == window.identity else None
    )
    worker.open_backend = Camera
    controls.user32.RegisterHotKey = controls.user32.UnregisterHotKey = lambda *_: True
    overlay.gui.CreateWindowEx = lambda *_: 1
    overlay.Overlay.isVisible = lambda _: showing
    overlay.Overlay.display = measured_display
    overlay.gui.SetWindowPos = show
    overlay.gui.ShowWindow = overlay.gui.DestroyWindow = hide
    overlay.gui.GetWindowLong = lambda *_: overlay.STYLES
    overlay.submit_frame = submit

    process = psutil.Process()
    baseline_threads = {thread.ident for thread in threading.enumerate()}
    panel = app.Panel(config, enable_tray=False)
    panel.show()
    ownership = Instance(root, panel.restore_panel)
    assert ownership.open()
    source = Source()
    source.change(1, version="1", translation=EXPECTED[0])
    updater = panel.service.updater
    updater.http_factory = source
    online(updater)
    assert updater.check(download=True)
    finish(updater)
    finish(updater)
    panel.service.reload_library()
    assert panel.service.has_library

    def sample(stage, start, previous_sample):
        now = perf_counter()
        cpu = process.cpu_times()
        cpu_total = cpu.user + cpu.system
        old_time, old_cpu = previous_sample or (now, cpu_total)
        emit(
            stage=stage,
            elapsed_s=round(now - start, 3),
            window_s=round(now - old_time, 3),
            cpu_percent_one_core=round(100 * (cpu_total - old_cpu) / (now - old_time), 2)
            if now > old_time
            else None,
            rss_mib=round(process.memory_info().rss / 2**20, 2),
            threads=process.num_threads(),
            handles=process.num_handles(),
            counters=counts,
            first_correct=len(delays),
        )
        return now, cpu_total

    def select(index):
        nonlocal cursor, stable, phase_at
        cursor, stable, phase_at = index, None, perf_counter()

    def begin():
        panel.service.begin(window.identity, Mode.LISTEN, 0, panel.preferences)
        assert panel.service.running
        counts["start"] += 1

    def stop():
        panel.service.stop()
        assert not panel.service.running
        counts["stop"] += 1

    themes = cycle(("gold", "mist", "pine", "warm"))
    pages = cycle(tuple(panel.page_widgets))
    version = 1
    commit_id = 1
    action = settled = None
    if content_updates:
        warming = perf_counter()
        warmup()
        emit(stage="ocr_prewarm", elapsed_s=round(perf_counter() - warming, 3))
    start = perf_counter()
    initial = sample("start", start, None)
    latest = initial
    next_sample = start + min(30, cycle_seconds)
    last_event = -1
    steps = 10

    def current_library():
        return state_candidate(updater.path)

    try:
        while (now := perf_counter()) - start < seconds:
            elapsed = now - start
            event = int(elapsed * steps / cycle_seconds)
            if event != last_event:
                assert event == last_event + 1, (event, last_event)
                last_event = event
                step = event % steps
                if step == 0:
                    if content_updates:
                        assert action is None or settled == "verified", (action, settled)
                        if panel.preferences.fixed:
                            assert panel.save_panel_preferences(fixed=False)
                        before = current_library()
                        active_dialogue = (before[1], EXPECTED[1])
                        action = ("install", "withdraw", "rollback")[counts["cycle"] % 3]
                        settled = None
                    counts["cycle"] += 1
                    assert panel.save_panel_preferences(theme=next(themes))
                    panel.go(next(pages))
                    assert not panel.grab().isNull()
                    select(0)
                    begin()
                elif step in (1, 4, 7):
                    select(1)
                elif step == 2:
                    focused = False
                    panel.service.tick()
                elif step == 3:
                    focused = True
                    select(0)
                elif step == 5:
                    panel.service.pause_or_resume()
                    assert panel.service.paused
                elif step == 6:
                    select(0)
                    panel.service.pause_or_resume()
                    assert not panel.service.paused
                    counts["pause_resume"] += 1
                elif step == 8:
                    select(2)
                    if content_updates and action in ("install", "withdraw"):
                        commit_id += 1
                        candidate = (
                            (before[0] + 1, REVISED[0])
                            if action == "install"
                            else (before[0] + 1, WITHDRAWN)
                        )
                        source.change(
                            commit_id, version=str(candidate[0]), translation=candidate[1]
                        )
                        assert updater.check(download=True)
                        settled = "staging"
                    elif not content_updates and counts["cycle"] % 3 == 1:
                        version += 1
                        source.change(version, version=str(version), translation=EXPECTED[0])
                        assert updater.check(download=True)
                else:
                    stop()
            panel.service.poll_jobs()
            if content_updates and step >= 8 and not panel.service.busy and not updater.job:
                if settled == "staging":
                    assert state_candidate(updater.pending) == candidate
                    assert current_library() == before
                    if action == "withdraw":
                        commit_id += 1
                        source.change(commit_id, version=str(before[0]), translation=before[1])
                        assert updater.check()
                        settled = "rechecking"
                    else:
                        settled = "ready"
                elif settled == "rechecking":
                    assert updater.remote.commit == source.commit and not updater.can_install()
                    assert current_library() == before
                    settled = "ready"
                elif step == 9 and action == "rollback":
                    if settled is None:
                        assert panel.service.rollback_library()
                        settled = "restoring"
                    elif settled == "restoring":
                        panel.library_controls.save_rollback_fix()
                        assert panel.config.saved.fixed and updater.preferences.fixed
                        assert current_library() == (before[0] - 1, EXPECTED[0])
                        counts["rollback"] += 1
                        settled = "verified"
                elif step == 9 and settled == "ready":
                    assert current_library() == (candidate if action == "install" else before)
                    counts["update" if action == "install" else "withdrawal"] += 1
                    settled = "verified"
            if (
                not content_updates
                and step == 9
                and counts["update"] != version - 1
                and not updater.job
            ):
                current = library_info(updater.path).get("wiki_version")
                counts["update"] = int(current) - 1
            qt.processEvents()
            if now >= next_sample:
                latest = sample("warm" if latest == initial else "running", start, latest)
                next_sample += min(60, cycle_seconds * 2)
            sleep(0.06)
        latest = sample("end", start, latest)
    finally:
        panel.exit_program()
        ownership.close()
        panel.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        qt.processEvents()
        gc.collect()
        sample("after_exit", start, latest)
        qt.quit()

    unlocked = not (root / "panel.lock").exists()
    leftovers = sorted(
        path.name
        for path in root.iterdir()
        if path.name.startswith("wiki-")
        and path.is_dir()
        or path.name.endswith((".pending.sqlite3", ".switch.sqlite3", "-journal", "-wal", "-shm"))
    )
    scratch = root / "closed-files"
    scratch.mkdir()
    for path in root.glob("*.sqlite3"):
        path.replace(scratch / path.name)
        (scratch / path.name).replace(path)
    own_threads = [
        thread.name for thread in threading.enumerate() if thread.ident not in baseline_threads
    ]
    from spas.latency import percentiles

    emit(
        stage="verdict",
        errors=errors,
        unlocked=unlocked,
        transient_files=leftovers,
        python_threads_after_exit=own_threads,
        children=[item.pid for item in process.children(recursive=True)],
        captions=sorted(seen),
        unexpected_clears=clears,
        wrong_displays=wrong,
        first_correct_n=len(delays),
        first_correct_p50_p95_ms=percentiles(delays),
        counters=counts,
    )
    assert not (errors or leftovers or own_threads or process.children() or clears or wrong)
    assert unlocked and counts["camera_open"] == counts["camera_close"]
    assert counts["update"] > 0 and seen == set(
        EXPECTED + (REVISED[0],) if content_updates else EXPECTED
    )
    if content_updates:
        assert counts["withdrawal"] and counts["rollback"] and settled == "verified"
        assert len(delays) == 6 * counts["cycle"]


def state_candidate(path):
    with closing(connect_readonly(path)) as db:
        version = db.execute("SELECT value FROM metadata WHERE key='wiki_version'").fetchone()[0]
        text = db.execute("SELECT en FROM texts WHERE id='1'").fetchone()[0]
    return int(version), text


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seconds", type=float, default=1830)
    parser.add_argument("--cycle-seconds", type=float, default=30)
    parser.add_argument("--content-updates", action="store_true")
    args = parser.parse_args()
    main(args.seconds, args.cycle_seconds, content_updates=args.content_updates)
