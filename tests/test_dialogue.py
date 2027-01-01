from concurrent.futures import Future
from dataclasses import replace

import numpy as np
import pytest
from benchmark_phase2b import game_frame
from PIL import Image, ImageDraw, ImageFont

from spas import pipeline
from spas.detection import Gate, locate, same
from spas.geometry import Rect, Target
from spas.model import Line, Match
from spas.ocr import sample_image
from spas.pipeline import Pipeline, Result, Ticket
from spas.reading import Reading, Row, read_region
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


def test_centered_highlight_above_named_dialogue_is_excluded():
    clean = strip(text="请先把桌上的信交给那位守夜人")
    noisy = clean.copy()
    noisy[42:46, 881:911] = 240
    noisy[37:51, 894:898] = 240
    presented = locate(noisy, 1)
    assert len(presented.lines) == 1 and presented.speaker
    assert presented.rejected_rows == 1 and same(locate(clean, 1), presented)
    reading = read_region(noisy, presented)
    assert reading.text == "请先把桌上的信交给那位守夜人"
    assert reading.speaker == "小禾" and reading.confidence > 0.9


@pytest.mark.parametrize("score", [93, 100])
def test_noisy_first_ocr_row_is_only_removed_for_exact_match(monkeypatch, score):
    image = strip(second="明天再见吧")
    region = locate(image)
    bad = Row((880, 77, 900, 91), "P", 0.26)
    good = Row((700, 110, 1040, 140), "请审查桌上的信件。", 0.997)
    noisy = Reading(bad.text + good.text, bad.confidence, rows=(bad, good))
    monkeypatch.setattr(pipeline, "read_region", lambda *args, **kwargs: noisy)
    rect = Rect(0, 0, 2560, 1440)
    session = Session(Target(1, 2, rect, rect, rect, "fixture", 96), 2, 1)
    line = Line("1", good.text, "Please review the letter.")

    def resolve(reading, _):
        if reading.text == good.text:
            return Match("fixture", score, line)
        return Match("OCR 置信度不足", retry=True)

    outcome = pipeline.evaluate(Ticket(session, 1, 1, 1), image, region, resolve, None, False)
    assert outcome.reading.rows == (bad, good)
    assert outcome.reading.noise_removed == (score == 100)
    assert outcome.match.line == (line if score == 100 else None)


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


@pytest.mark.parametrize("dimensions,tail", [((1920, 1080), "灯"), ((1920, 1200), "守夜人。")])
def test_mixed_long_name_and_short_tail_ocr(dimensions, tail):
    client = Rect(0, 0, *dimensions)
    box = client.chinese
    text = "沿着河岸走过石桥，往东就能看见一座亮着灯的"
    frame = game_frame(client, text, tail, bright=True)
    image = frame[box.y : box.y + box.h, box.x : box.x + box.w]
    region = locate(image, client.h / 1440)
    assert region.speaker and len(region.lines) == 2 and not region.incomplete
    assert region.lines[0][0] > region.speaker[2]
    reading = read_region(image, region, with_name=False)
    assert reading.text == text + tail and reading.without_noise() is None


def test_low_confidence_aligned_han_tail_is_not_discarded_as_background():
    body = Row((174, 24, 574, 50), "沿着河岸走过石桥", 0.99)
    tail = Row((173, 64, 204, 83), "灯", 0.40)
    reading = Reading(body.text + tail.text, 0.4, rows=(body, tail))
    assert reading.without_noise() is None


def test_late_tail_discards_pending_prefix_and_then_returns_to_single_line():
    screen = Rect(0, 0, 1920, 1200)
    session = Session(Target(1, 2, screen, screen, screen, "fixture", 96), 2, 1)
    box = screen.chinese
    pool = Delayed()
    flow = Pipeline(pool)

    def crop(text, tail="", stage="complete"):
        frame = game_frame(screen, text, tail, stage=stage)
        return frame[box.y : box.y + box.h, box.x : box.x + box.w]

    def step(index, image):
        now = 1 + index * 0.1
        return flow.step(Snapshot(session, index, timestamp=now, image=image), now)

    def complete(text, id_):
        hit = Match("exact", 100, Line(id_, text, id_))
        pool.job.set_result(Result(flow.ticket, Reading(text, 0.99), hit, 1, 1))

    first = "沿着河岸走过石桥，往东就能看见一座亮着灯的"
    last = "渡船已经到了。"
    prefix, wrapped, single = crop(first, "小屋。", "prefix"), crop(first, "小屋。"), crop(last)
    assert step(1, prefix).display is None
    assert step(2, prefix).display is None
    complete(first, "prefix")
    assert step(3, wrapped).display is None and flow.discarded == 1
    assert step(4, wrapped).display is None
    complete(first + "小屋。", "wrapped")
    assert step(5, wrapped).display.match.line.id == "wrapped"
    step(6, single)
    step(7, single)
    complete(last, "single")
    assert step(8, single).display.match.line.id == "single"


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


def test_unchanged_visual_frames_keep_current_english():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(10, 20, screen, screen, screen, "fixture", 96), 2, 1)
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
            Snapshot(session, n, timestamp=timestamp, image=a),
            timestamp,
        )
        assert state.result.ticket == ticket
        assert flow.job is None


def test_latency_restarts_after_a_stable_unmatched_line_without_a_blank_frame():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(10, 20, screen, screen, screen, "fixture", 96), 2, 1)
    pool = Delayed()
    flow = Pipeline(pool)
    first, second = sample_image(), sample_image("我们明天再见")

    def step(n, at, image):
        return flow.step(Snapshot(session, n, timestamp=at, image=image), at)

    step(1, 1.0, first)
    step(2, 1.2, first)
    pool.job.set_result(Result(flow.ticket, Reading("未命中", 1), Match("无候选"), 1, 1))
    assert step(3, 1.3, first).result.match.line is None
    step(4, 9.0, second)
    step(5, 9.2, second)
    assert flow.ticket.timing.changed_at == 9.0
    assert flow.ticket.timing.outline_at == 9.0


def test_visual_early_ocr_confirms_latest_outline_without_input():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(10, 20, screen, screen, screen, "fixture", 96), 2, 1)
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
    session = Session(Target(10, 20, screen, screen, screen, "fixture", 96), 2, 1)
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


def test_visual_early_ocr_fuzzy_hit_falls_back_to_stable_ocr():
    screen = Rect(0, 0, 2560, 1440)
    target = Target(10, 20, screen, screen, screen, "fixture", 96)
    image = sample_image()
    hit = Match("模糊匹配", 93, Line("1", "新句", "Next line."))
    session = Session(target, 2, 1)
    pool = Delayed()
    flow = Pipeline(pool)

    def step(n, when):
        return flow.step(Snapshot(session, n, timestamp=when, image=image), when)

    assert not step(1, 1.01).result and flow.ticket is None
    assert not step(2, 1.08).result
    early = flow.ticket
    assert early.timing.speculative
    pool.job.set_result(Result(early, Reading("新句", 1), hit, 1, 1))
    assert not step(3, 1.18).result
    current = flow.ticket
    assert current.sequence == 3 and not current.timing.speculative
    assert current.timing.attempt == 2
    pool.job.set_result(Result(current, Reading("新句", 1), hit, 1, 1))
    assert step(4, 1.21).result.ticket == current
