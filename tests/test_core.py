from dataclasses import replace
from threading import Event
from time import perf_counter, sleep

import numpy as np
import pytest

from spas import worker
from spas.geometry import Rect, Target
from spas.matcher import Line, lookup, normalize
from spas.ocr import recognize, sample_image
from spas.worker import Session, Snapshot, Worker, diagnose

SCREEN = Rect(-2560, 0, 2560, 1440)
TARGET = Target(1, 2, SCREEN, SCREEN, SCREEN, "test", 96)


@pytest.mark.parametrize("w,h,dpi", [(2560, 1440, 96), (1920, 1080, 120), (1280, 720, 144)])
def test_physical_layout(w, h, dpi):
    client = Rect(-w, 0, w, h)
    target = replace(TARGET, client=client, dpi=dpi)
    x, y, right, bottom = target.window_crop(w, h)
    assert x == pytest.approx(0.20 * w, abs=1)
    assert y == pytest.approx(0.82 * h, abs=1)
    assert right == pytest.approx(0.80 * w, abs=1)
    assert bottom == pytest.approx(0.90 * h, abs=1)
    assert bottom < client.english.y
    assert client.english.relative(client)[3] <= h


def test_decorated_window_and_clipping():
    client = Rect(10, 30, 1280, 720)
    target = replace(TARGET, client=client, bounds=Rect(8, 0, 1284, 752))
    x, y, r, b = target.window_crop(1284, 752)
    assert (x, y, r, b) == (258, 620, 1026, 678)
    with pytest.raises(ValueError):
        target.window_crop(1400, 900)
    with pytest.raises(ValueError):
        client.relative(SCREEN)


def test_conservative_lookup():
    assert normalize("ＡＢＣ… 。。。\n") == "ABC"
    assert lookup("再见。", 1)[0] is None
    assert lookup("再见", 1, speaker="小禾")[0].en == "Goodbye."
    assert lookup("今晚的月亮很美", 0.5)[0] is None
    assert lookup("不同的句子", 0.99)[0] is None
    assert lookup("再见", 1, [Line("a", "再见", "")])[0] is None
    assert lookup("欢迎回来，小鱼", 1)[0] is None
    assert lookup("欢迎回来，小鱼", 1, player="小鱼")[0].en == "Welcome back, 小鱼."


@pytest.mark.parametrize("text,key", [("今晚的月亮很美", "demo-1"), ("我们明天再见", "demo-2")])
def test_real_cpu_ocr(text, key):
    observed, score = recognize(sample_image(text))
    assert normalize(observed) == text
    line, _ = lookup(observed, score)
    assert line.id == key and score >= 0.85


@pytest.mark.parametrize("text,key", [("今晚的月亮很美", "demo-1"), ("我们明天再见", "demo-2")])
def test_1440p_dialogue_strip(text, key):
    strip = np.pad(sample_image(text), ((8, 8), (356, 356), (0, 0)))
    assert strip.shape == (144, 1792, 3)
    observed, score = recognize(strip)
    assert normalize(observed) == text
    line, _ = lookup(observed, score)
    assert line.id == key and score >= 0.85


def test_mailbox_rejects_stale_frames():
    controller = Worker()
    first = Session(TARGET, 0, 1)
    second = Session(TARGET, 0, 2)
    controller.select(first)
    frame = Snapshot(first, 1, image=np.zeros((2, 2, 3)))
    controller.publish(frame)
    assert controller.latest is frame
    controller.select(None)
    controller.publish(frame)
    assert controller.latest.image is None
    controller.select(second)
    controller.publish(frame)
    assert controller.latest.session == second and controller.latest.image is None


def wait_for(predicate):
    end = perf_counter() + 3
    while not predicate() and perf_counter() < end:
        sleep(0.02)
    assert predicate()


def test_focus_lost_mid_read_and_restore(monkeypatch):
    state = [TARGET]
    reading, release, closed = Event(), Event(), Event()

    class Fake:
        def read(self):
            reading.set()
            release.wait(timeout=2)
            return np.zeros((2, 2, 3), np.uint8)

        def close(self):
            closed.set()

    monkeypatch.setattr(worker, "foreground", lambda _: state[0])
    monkeypatch.setattr(worker, "open_backend", lambda *_: Fake())
    controller = Worker()
    controller.start()
    try:
        controller.select(Session(TARGET, 1, 1))
        assert reading.wait(2)
        state[0] = None
        release.set()
        assert closed.wait(2)
        assert controller.latest.image is None
        controller.select(None)
        state[0] = TARGET
        controller.select(Session(TARGET, 1, 2))
        wait_for(lambda: controller.latest.sequence > 0)
        assert "近黑帧" in controller.latest.status
    finally:
        controller.shutdown()
    assert not controller.is_alive()


def test_failure_backoff(monkeypatch):
    calls = []

    def fail(*args):
        calls.append(perf_counter())
        raise RuntimeError("0x887A0026")

    monkeypatch.setattr(worker, "foreground", lambda _: TARGET)
    monkeypatch.setattr(worker, "open_backend", fail)
    controller = Worker()
    controller.start()
    try:
        controller.select(Session(TARGET, 1, 1))
        wait_for(lambda: len(calls) >= 2)
        assert calls[1] - calls[0] >= 0.45
        assert diagnose(RuntimeError("0x887A0026")) in controller.latest.status
    finally:
        controller.shutdown()


def test_static_timeout_resumes_without_reopening(monkeypatch):
    resume = Event()
    opens = []

    class Static:
        def read(self):
            if resume.is_set():
                return np.full((2, 2, 3), 100, dtype=np.uint8)
            return None

        def close(self):
            pass

    def open_static(*args):
        opens.append(args)
        return Static()

    monkeypatch.setattr(worker, "foreground", lambda _: TARGET)
    monkeypatch.setattr(worker, "open_backend", open_static)
    controller = Worker()
    controller.start()
    try:
        controller.select(Session(TARGET, 1, 1))
        wait_for(lambda: "暂无新帧" in controller.latest.status)
        assert controller.latest.image is None
        resume.set()
        wait_for(lambda: controller.latest.sequence > 0)
        assert controller.latest.status == "已取帧" and len(opens) == 1
    finally:
        controller.shutdown()
    assert controller.latest.image is None
