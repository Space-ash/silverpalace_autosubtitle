from concurrent.futures import Future
from dataclasses import replace

import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont

from spas.detection import Gate, locate, same
from spas.geometry import Rect, Target
from spas.model import Line, Match
from spas.ocr import sample_image
from spas.pipeline import Pipeline, Result
from spas.reading import Reading, read_region
from spas.worker import Session, Snapshot


def strip(speaker="小禾", text="今晚的月亮很美", second=""):
    image = Image.new("RGB", (1792, 144), "#233347")
    pen = ImageDraw.Draw(image)
    font = ImageFont.truetype("msyh.ttc", 30)
    x = 896 - pen.textlength(speaker + text, font) / 2 - 12
    pen.text((x, 72), speaker, font=font, fill=(217, 201, 118))
    pen.text((x + pen.textlength(speaker, font) + 24, 72), text, font=font, fill=(239, 239, 239))
    if second:
        pen.text((896, 125), second, font=font, fill="white", anchor="mm")
    return np.array(image)[:, :, ::-1].copy()


def test_name_and_body_and_background():
    image = strip()
    region = locate(image)
    assert region.speaker and len(region.lines) == 1
    different = image.copy()
    different[image[:, :, 0] == 71] = (51, 40, 55)
    assert same(region, locate(different))
    assert not same(region, locate(strip(text="今晚的月亮真美")))
    assert len(locate(strip(second="我们明天再见")).lines) == 2
    reading = read_region(image, region)
    assert reading.text == "今晚的月亮很美"
    assert reading.speaker == "小禾"


def test_gate_retry_and_stability():
    gate = Gate()
    region = locate(sample_image())
    assert not gate.observe(region, 1)
    assert not gate.observe(region, 1.1)
    assert gate.observe(region, 1.2)
    gate.sent()
    assert not gate.observe(region, 5)
    gate.retry(5)
    assert gate.observe(region, 5.4)
    gate.sent()
    gate.retry(6)
    assert not gate.observe(region, 7)


class Delayed:
    def submit(self, *args):
        self.job = Future()
        return self.job


def test_wrapped_left_aligned_second_line():
    image = Image.new("RGB", (1792, 144), "#25324b")
    pen = ImageDraw.Draw(image)
    font = ImageFont.truetype("msyh.ttc", 30)
    pen.text((310, 32), "木桥边的守夜人", font=font, fill=(217, 201, 118))
    pen.text(
        (555, 32), "沿着河岸一直往前走就能看见老木桥还有那座很高的钟楼。", font=font, fill="white"
    )
    pen.text((310, 75), "明天再见。", font=font, fill="white")
    region = locate(np.array(image)[:, :, ::-1].copy())
    assert len(region.lines) == 2 and region.lines[1][0] < 330


def test_repeated_dialogue_requires_fresh_stable_frames_after_blank():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(1, 2, screen, screen, screen, "test", 96), 2, 1)
    pool = Delayed()
    flow = Pipeline(pool)
    a = sample_image()

    def step(n, image, selection=session):
        return flow.step(Snapshot(selection, n, timestamp=n * 0.2, image=image), n * 0.2)

    hit = Match("精确匹配", 100, Line("1", "旧句", "Old line."))
    reading = Reading("旧句", 1)
    step(1, a)
    step(2, a)
    first = flow.ticket
    pool.job.set_result(Result(first, reading, hit, 1, 1))
    assert step(2, a).result is None
    assert step(3, a).result.match == hit
    assert not step(4, np.zeros_like(a)).result
    # A brief return of the glyphs produces no new result.
    blank = np.zeros_like(a)
    assert step(5, a).result is None
    assert step(6, blank).result is None
    assert flow.ticket == first
    # A repeat with its own stable OCR ticket and subsequent observation is valid.
    assert step(7, a).result is None
    assert step(8, a).result is None
    repeat = flow.ticket
    assert repeat.generation > first.generation and repeat.session == first.session
    pool.job.set_result(Result(repeat, reading, hit, 1, 1))
    assert step(8, a).result is None
    assert step(9, a).result.ticket == repeat


def test_skip_and_disappear_and_focus():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(10, 20, screen, screen, screen, "fixture", 96), 0, 1)
    pool = Delayed()
    flow = Pipeline(pool)
    a, b = sample_image(), sample_image("我们明天再见")

    def step(n, image, selection=session):
        return flow.step(Snapshot(selection, n, timestamp=n * 0.2, image=image), n * 0.2)

    step(1, a)
    step(2, a)
    first = flow.ticket
    step(3, b)
    pool.job.set_result(Result(first, Reading("旧句", 1), None, 30, 0))
    assert step(4, b).result is None
    assert flow.discarded == 1
    pool.job.set_result(Result(flow.ticket, Reading("新句", 1), None, 30, 0))
    assert step(5, b).result.reading.text == "新句"
    assert step(6, np.zeros_like(b)).result is None
    step(7, b)
    step(8, b)
    old = flow.ticket
    step(9, None, None)
    pool.job.set_result(Result(old, Reading("切出", 1), None, 30, 0))
    assert step(10, b, replace(session, generation=2)).result is None
    assert flow.discarded == 2


def test_input_without_visual_change_keeps_current_english():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(10, 20, screen, screen, screen, "fixture", 96), 2, 1, True)
    pool = Delayed()
    flow = Pipeline(pool)
    a = sample_image()
    flow.step(Snapshot(session, 1, timestamp=1.0, image=a), 1.0)
    flow.step(Snapshot(session, 2, timestamp=1.2, image=a), 1.2)
    ticket = flow.ticket
    hit = Match("精确匹配", 100, Line("1", "旧句", "Current line."))
    pool.job.set_result(Result(ticket, Reading("旧句", 1), hit, 1, 1))
    flow.step(Snapshot(session, 3, timestamp=1.3, image=a), 1.3)
    for n in range(4, 10):
        timestamp = 1.3 + (n - 3) * 0.03
        state = flow.step(
            Snapshot(session, n, timestamp=timestamp, image=a, input_at=1.31, boosted=True),
            timestamp,
        )
        assert state.result.ticket == ticket
        assert flow.job is None


def test_speculation_confirms_future_frames_and_discards_a_skipped_line():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(10, 20, screen, screen, screen, "fixture", 96), 2, 1, True)
    pool = Delayed()
    flow = Pipeline(pool)
    a, b = sample_image(), sample_image("我们明天再见")
    hit = Match("精确匹配", 100, Line("1", "新句", "Next line."))

    def step(n, when, image, selection=session):
        return flow.step(
            Snapshot(selection, n, timestamp=when, image=image, input_at=1.0, boosted=True),
            when,
        )

    assert not step(1, 1.01, a).result
    first = flow.ticket
    assert first.timing.speculative
    assert not step(2, 1.05, b).result
    assert pool.job is flow.job and flow.ticket == first
    pool.job.set_result(Result(first, Reading("旧句", 1), hit, 1, 1))
    # The completion itself wakes the pipeline, even without a new capture.
    assert not step(2, 1.05, b).result and flow.discarded == 1
    second = flow.ticket
    assert second.generation > first.generation and second.timing.speculative
    pool.job.set_result(Result(second, Reading("新句", 1), hit, 1, 1))
    assert not step(2, 1.05, b).result
    assert not step(3, 1.09, b).result
    assert not step(4, 1.15, b).result
    assert step(5, 1.21, b).result.ticket == second
    assert not step(6, 1.24, None, None).result


def test_latency_restarts_after_a_stable_unmatched_line_without_a_blank_frame():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(10, 20, screen, screen, screen, "fixture", 96), 2, 1)
    pool = Delayed()
    flow = Pipeline(pool)
    first, second = sample_image(), sample_image("我们明天再见")

    def step(n, at, image, input_at=None):
        return flow.step(Snapshot(session, n, timestamp=at, image=image, input_at=input_at), at)

    step(1, 1.0, first, 0.9)
    step(2, 1.2, first, 0.9)
    pool.job.set_result(Result(flow.ticket, Reading("未命中", 1), Match("无候选"), 1, 1))
    assert step(3, 1.3, first).result.match.line is None
    step(4, 9.0, second, 8.9)
    step(5, 9.2, second, 8.9)
    assert flow.ticket.timing.changed_at == 9.0
    assert flow.ticket.timing.outline_at == 9.0
    assert flow.ticket.timing.input_at == 8.9


def test_visual_early_ocr_confirms_latest_outline_without_input():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(10, 20, screen, screen, screen, "fixture", 96), 2, 1, True)
    pool = Delayed()
    flow = Pipeline(pool)
    partial, complete = sample_image("我们明天"), sample_image("我们明天再见")

    def step(n, when, image=complete):
        return flow.step(Snapshot(session, n, timestamp=when, image=image), when)

    step(1, 1.0, partial)
    step(2, 1.1)
    assert flow.job is None  # Two different outlines don't qualify.
    step(3, 1.2)
    ticket = flow.ticket
    assert ticket.timing.early_source == "visual"
    assert ticket.timing.candidate_at - ticket.timing.outline_at == pytest.approx(0.1)
    hit = Match("精确匹配", 100, Line("1", "我们明天再见", "See you tomorrow."))
    pool.job.set_result(Result(ticket, Reading("我们明天再见", 1), hit, 1, 1))
    assert not step(3, 1.2).result  # Completion alone cannot show English.
    assert not step(4, 1.24).result  # Later frame arrives before the stability threshold.
    assert step(5, 1.26).result.ticket == ticket


def test_visual_early_ocr_never_shows_after_another_outline_change():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(10, 20, screen, screen, screen, "fixture", 96), 2, 1, True)
    pool = Delayed()
    flow = Pipeline(pool)
    a, b = sample_image(), sample_image("我们明天再见")

    def step(n, when, image):
        return flow.step(Snapshot(session, n, timestamp=when, image=image), when)

    step(1, 1.0, a)
    step(2, 1.1, a)
    ticket = flow.ticket
    assert ticket.timing.early_source == "visual"
    step(3, 1.2, b)
    pool.job.set_result(
        Result(ticket, Reading("旧句", 1), Match("精确匹配", 100, Line("1", "旧句", "Old.")), 1, 1)
    )
    assert not step(4, 1.3, b).result
    assert flow.discarded == 1
    assert flow.ticket.generation != ticket.generation


@pytest.mark.parametrize("enabled", [False, True])
def test_speculative_fuzzy_hit_falls_back_and_off_keeps_legacy_wait(enabled):
    screen = Rect(0, 0, 2560, 1440)
    target = Target(10, 20, screen, screen, screen, "fixture", 96)
    image = sample_image()
    hit = Match("模糊匹配", 93, Line("1", "新句", "Next line."))
    session = Session(target, 2, 1, enabled)
    pool = Delayed()
    flow = Pipeline(pool)

    def step(n, when):
        return flow.step(
            Snapshot(session, n, timestamp=when, image=image, input_at=1.0, boosted=True),
            when,
        )

    assert not step(1, 1.01).result
    assert (flow.ticket is not None) == enabled
    if enabled:
        early = flow.ticket
        pool.job.set_result(Result(early, Reading("新句", 1), hit, 1, 1))
    assert not step(2, 1.08).result
    assert not step(3, 1.18).result
    current = flow.ticket
    assert current.sequence == 3 and not current.timing.speculative
    assert current.timing.attempt == (2 if enabled else 1)
    pool.job.set_result(Result(current, Reading("新句", 1), hit, 1, 1))
    assert step(4, 1.21).result.ticket == current
