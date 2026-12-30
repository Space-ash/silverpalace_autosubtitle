from concurrent.futures import Future
from dataclasses import replace

import numpy as np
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


def test_old_text_does_not_flash_back_after_fade():
    screen = Rect(0, 0, 2560, 1440)
    session = Session(Target(1, 2, screen, screen, screen, "test", 96), 2, 1)
    pool = Delayed()
    flow = Pipeline(pool)
    a = sample_image()

    def step(n, image, selection=session):
        return flow.step(Snapshot(selection, n, timestamp=n * 0.2, image=image), n * 0.2)

    hit = Match("精确匹配", 100, Line("1", "旧句", "Old line."))
    step(1, a)
    step(2, a)
    pool.job.set_result(Result(flow.ticket, Reading("旧句", 1), hit, 1, 1))
    assert step(2, a).result is None
    assert step(3, a).result.match == hit
    assert not step(4, np.zeros_like(a)).result
    # Old glyphs can return after the previous time-based cooldown.
    step(12, a)
    step(13, a)
    pool.job.set_result(Result(flow.ticket, Reading("旧句", 1), hit, 1, 1))
    assert step(14, a).result is None
    assert step(15, sample_image("另一句")).result is None
    assert flow.discarded == 1
    # Even a long blank may have been a transient loss of the subtitle crop.
    blank = np.zeros_like(a)
    assert step(16, blank).result is None
    assert step(23, blank).result is None
    step(24, a)
    step(25, a)
    pool.job.set_result(Result(flow.ticket, Reading("旧句", 1), hit, 1, 1))
    assert step(26, a).result is None
    restarted = replace(session, generation=2)
    step(27, a, restarted)
    step(28, a, restarted)
    pool.job.set_result(Result(flow.ticket, Reading("旧句", 1), hit, 1, 1))
    assert step(29, a, restarted).result.match == hit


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
