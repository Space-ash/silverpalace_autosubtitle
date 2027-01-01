"""Replay the same synthetic frames through four ROI/detection variants."""

import argparse
import os
import subprocess
from concurrent.futures import Future
from statistics import mean
from time import perf_counter, process_time
from types import ModuleType
from unittest.mock import patch

import numpy as np
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtWidgets import QApplication

from spas import detection, pipeline
from spas.geometry import DEFAULT_CHINESE, WIDE_CHINESE, Rect, Target
from spas.latency import percentiles
from spas.model import Line, Match, normalize
from spas.ocr import warmup
from spas.overlay import render_frame
from spas.worker import Session, Snapshot

BASELINE = "e3b6a352062a5c89c21b10fda84bc48f3c9f0d00"
SINGLES = (
    "今夜的渡船仍在等候。",
    "请把行李留在石桥边。",
    "巡夜的人已经回来了。",
    "明早去河边等我。",
)
DOUBLES = (
    ("沿着河岸走过石桥，往东就能看见一座亮着灯的", "小屋。"),
    ("听到三声钟响之后，把那封写好的信交给桥头的", "守夜人。"),
    ("如果回来的时候雾气太重，就点亮我们留下的那盏", "灯。"),
    ("数完船上的木箱，再帮我找到藏在门后面的那一", "串钥匙。"),
)
NAME = "北边渡口的守夜人"


def legacy_detector():
    # Load the earlier detector from project history to keep the benchmark reproducible.
    code = subprocess.check_output(["git", "show", f"{BASELINE}:src/spas/detection.py"])
    module = ModuleType("phase2a_detector")
    exec(compile(code, "phase2a_detector", "exec"), module.__dict__)  # noqa: S102

    def locate(image, scale):
        old = module.locate(image, scale)
        return (
            detection.Region(old.mask, old.lines, old.speaker, old.rejected_rows, old.ink)
            if old
            else None
        )

    return locate


def game_frame(client, first, tail="", *, stage="complete", bright=False, mixed=True):
    w, h = client.w, client.h
    image = Image.new("RGB", (w, h), "#738180" if bright else "#1b2638")
    pen = ImageDraw.Draw(image)
    pen.rectangle((0, 0, w // 2, round(h * 0.76)), fill="#283847")
    font = ImageFont.truetype("msyh.ttc", round(h * 0.024))
    text_y = round(h * (0.831 if tail else 0.86))
    name_width = pen.textlength(NAME, font) + round(h * 0.015)
    left = round((w - name_width - pen.textlength(first, font)) / 2)
    if stage != "blank":
        for index, glyph in enumerate(NAME):
            x = left + pen.textlength(NAME[:index], font)
            fill = "#eee9cb" if mixed and index % 3 == 0 else "#dcc17a"
            pen.text((x, text_y), glyph, font=font, fill=fill, stroke_width=1, stroke_fill="black")
        text = first[:5] if stage == "partial" else first
        body_x = left + name_width
        pen.text(
            (body_x, text_y), text, font=font, fill="white", stroke_width=1, stroke_fill="black"
        )
        if tail and stage in ("complete", "fading"):
            fill = "white" if stage == "complete" else "#999999"
            pen.text(
                (body_x, text_y + round(h * 0.031)),
                tail,
                font=font,
                fill=fill,
                stroke_width=1,
                stroke_fill="black",
            )
    return np.asarray(image)[:, :, ::-1].copy()


class MeasuredOCR:
    def __init__(self):
        self.pending = None
        self.now = 0.0
        self.times = []
        self.retries = self.calls = 0
        self.truncated = False
        self.prefix = ""
        self.full_at = 0.0

    def submit(self, function, ticket, image, region, resolve, context, retry):
        future = Future()
        started = perf_counter()
        result = function(ticket, image, region, resolve, context, retry)
        elapsed = perf_counter() - started
        self.pending = (self.now + elapsed, future, result)
        self.times.append(result.ocr_ms)
        self.calls += len(region.lines)
        self.retries += int(retry)
        self.truncated |= bool(
            self.now >= self.full_at
            and self.prefix
            and (len(region.lines) < 2 or normalize(result.reading.text) == self.prefix)
        )
        return future

    def complete(self, now):
        _, future, result = self.pending
        self.pending = None
        self.now = now
        future.set_result(result)


def replay(client, crop, frames, first, tail, detector, fast):
    pool = MeasuredOCR()
    wrong, flicker, first_display = 0, 0, None
    expected = Line("correct", first + tail, "Please leave the lantern by the old stone bridge.")
    half = Line("prefix", first, "Please leave the lantern.")
    pool.prefix = normalize(first) if tail else ""
    layout, locating = [], []
    shown, changed_at, wait_ms = None, 0.4 if tail else 0.2, None
    pool.full_at = changed_at
    box = client.region(*crop)
    target = Target(1, 2, client, client, client, "bench", 96, roi=box)
    session = Session(target, 0, 1)
    slices = [frame[box.y : box.y + box.h, box.x : box.x + box.w].copy() for frame in frames]

    def resolve(reading, _):
        body = normalize(reading.text)
        if body == normalize(expected.zh):
            return Match("exact", 100, expected)
        if len(reading.rows) == 1 and pool.prefix and body == pool.prefix:
            return Match("prefix", 100, half)
        return Match("no match", retry=reading.confidence < 0.90)

    def locate(image, scale, **kwargs):
        start = perf_counter()
        region = detector(image, scale, **kwargs)
        locating.append((perf_counter() - start) * 1000)
        return region

    def display(state, now):
        nonlocal shown, wrong, flicker, first_display, wait_ms
        result = state.display
        line = result.match.line if result else None
        if line == shown:
            return
        elapsed = 0
        if line:
            start = perf_counter()
            render_frame(client.english, line.en, content_height=client.h)
            elapsed = (perf_counter() - start) * 1000
            layout.append(elapsed)
        if line == expected and first_display is None:
            first_display = (now - changed_at) * 1000 + elapsed
            wait_ms = (result.ticket.timestamp - changed_at) * 1000
        if shown == expected and line is None:
            flicker += 1
        wrong += int(line == half)
        shown = line

    cpu_start = process_time()
    flow = pipeline.Pipeline(pool, resolve=resolve, fast_single=fast)
    frame = Snapshot(session)
    with patch.object(pipeline, "locate", locate):
        for index in range(17):
            now = index / 10
            if pool.pending and pool.pending[0] < now:
                due = pool.pending[0]
                pool.complete(due)
                display(flow.step(frame, due), due)
            pool.now = now
            choice = (0, 1, 2, 2)[index] if index < 4 else 3
            frame = Snapshot(session, index + 1, timestamp=now, image=slices[choice])
            display(flow.step(frame, now), now)
    return (
        first_display,
        pool.truncated,
        wrong,
        flicker,
        pool.calls,
        (process_time() - cpu_start) * 1000,
        locating,
        pool.times,
        pool.retries,
        layout,
        wait_ms,
        flow.discarded,
    )


def p50p95(values):
    samples = list(values)
    return "/".join(f"{value:.2f}" for value in percentiles(samples)) if samples else "—"


def main(*, repaired_only=False):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    qt = QApplication([])
    warmup()
    repaired = ("repaired", DEFAULT_CHINESE, detection.locate, False)
    if repaired_only:
        variants = (repaired,)
    else:
        old = legacy_detector()
        variants = (
            ("2A", WIDE_CHINESE, old, False),
            ("ROI-only", DEFAULT_CHINESE, old, False),
            repaired,
            ("projected", DEFAULT_CHINESE, detection.locate, True),
        )
    for layout in ("single", "double"):
        examples = [(line, "") for line in SINGLES] if layout == "single" else DOUBLES
        for mode, crop, detector, fast in variants:
            trials = []
            for dimensions in ((1920, 1080), (1920, 1200)):
                client = Rect(0, 0, *dimensions)
                for index, (first, tail) in enumerate(examples):
                    frames = tuple(
                        game_frame(
                            client,
                            first,
                            tail,
                            stage=stage,
                            bright=index % 2 == 0,
                            mixed=bool(tail and index % 2 == 0),
                        )
                        for stage in (
                            "blank",
                            "partial",
                            "fading" if tail else "complete",
                            "complete",
                        )
                    )
                    trials.append(replay(client, crop, frames, first, tail, detector, fast))
            display, trunc, wrong, flicker, calls, cpu, loc, ocr, retries, draw, wait, drops = zip(
                *trials
            )
            n = len(trials)
            print(
                f"{layout:6} {mode:9} n={n} full={sum(t is not None for t in display)} "
                f"truncated={sum(trunc)} wrong={sum(wrong)} flicker={sum(flicker)} "
                f"ocr_rows={sum(calls)} retry={sum(retries)} discarded={sum(drops)} "
                f"cpu_ms/clip={mean(cpu):.1f} "
                f"locate_ms={p50p95(t for trace in loc for t in trace)} "
                f"ocr_ms={p50p95(t for trace in ocr for t in trace)} "
                f"wait_ms={p50p95(t for t in wait if t is not None)} "
                f"draw_ms={p50p95(t for trace in draw for t in trace)} "
                f"first_ms={p50p95(t for t in display if t is not None)}",
                flush=True,
            )
    qt.quit()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repaired-only", action="store_true")
    main(repaired_only=parser.parse_args().repaired_only)
