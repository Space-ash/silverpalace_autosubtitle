"""Offline comparison of visual prediction, OCR, and capture cadence."""

import argparse
from concurrent.futures import Future
from dataclasses import replace
from time import perf_counter
from unittest.mock import patch

from test_dialogue import strip

from spas import pipeline
from spas.detection import locate
from spas.geometry import Rect, Target
from spas.latency import percentiles
from spas.model import Line, Match, Position
from spas.ocr import warmup
from spas.pipeline import Pipeline, Result
from spas.reading import Reading, read_region
from spas.story_graph import Kind, StoryNode
from spas.worker import BASE_INTERVAL, BURST_INTERVAL, BURST_SECONDS, Session, Snapshot

TEXTS = (
    "河对岸的茶馆今天早上还开着门。",
    "她把新做的木牌挂在了桥头的那棵树上。",
)
BACKENDS = (
    ("BitBlt", 17, 0),
    ("DXGI", 3, 17),
    ("WGC", 1, 90),
)


class TimedOCR:
    def __init__(self, images, ocr_ms):
        self.images = images
        self.ocr_ms = ocr_ms
        self.now = 0
        self.pending = None
        self.scene = {}
        for index, text in enumerate(TEXTS):
            key = str(index)
            position = Position("bench", "1", key)
            self.scene[key] = StoryNode(
                position,
                Kind.LINEAR,
                key,
                Line(key, text, f"Fixture {index}", position=position),
                ("1",) if index == 0 else (),
                {},
            )

    def submit(self, _, ticket, image, *_args):
        assert self.pending is None
        line = int(image is self.images[-1])
        if image is self.images[0] or line:
            node = self.scene[str(line)]
            hit = Match("精确匹配", 100, node.line, position=node.position)
        else:
            hit = Match("可能仍在逐字显示")
        done = self.now + self.ocr_ms + 1
        timing = replace(
            ticket.timing,
            started_at=self.now / 1000,
            recognized_at=(done - 1) / 1000,
            finished_at=done / 1000,
            ocr_ms=self.ocr_ms,
            match_ms=1,
        )
        future = Future()
        result = Result(
            ticket, Reading(TEXTS[line], 0.98), hit, self.ocr_ms, 1, timing, scene=self.scene
        )
        self.pending = done, future, result
        return future

    def complete(self):
        if self.pending is None or self.now < self.pending[0]:
            return False
        _, future, result = self.pending
        self.pending = None
        future.set_result(result)
        return True


def simulate(images, target, backend, read_ms, source_interval, phase, *, predict, burst, animate):
    session = Session(target, backend, 1)
    pool = TimedOCR(images, 177 if animate else 223)
    text_at = 1000 + phase
    due = 0
    burst_until = -1
    source_at = -1
    pending = None
    snap = Snapshot(session)
    first = None
    first_source = None

    def boost(_session, _now):
        nonlocal due, burst_until
        if burst and pool.now >= burst_until + 500:
            burst_until = pool.now + round(BURST_SECONDS * 1000)
            due = min(due, pool.now)

    flow = Pipeline(pool, predict=predict, burst=boost)
    for now in range(2500):
        pool.now = now
        frame_ready = False
        if pending is not None and now == pending[0]:
            _, captured = pending
            if animate:
                line = min(3, 1 + (captured - text_at) // 109) if captured >= text_at else 0
            else:
                line = int(captured >= text_at)
            snap = Snapshot(
                session,
                snap.sequence + 1,
                timestamp=now / 1000,
                read_ms=read_ms,
                image=images[line],
                captured_at=captured / 1000,
            )
            pending = None
            frame_ready = True
        if pending is None and now >= due:
            period = BURST_INTERVAL if now < burst_until else BASE_INTERVAL
            due = now + round(period * 1000)
            captured = now // source_interval * source_interval if source_interval else now
            if captured > source_at:
                pending = (now + read_ms, captured)
                source_at = captured
        ocr_ready = pool.complete()
        if not (frame_ready or ocr_ready):
            continue
        state = flow.step(snap, now / 1000)
        if not (state.result and state.result.match.line and state.result.match.line.id == "1"):
            continue
        if first is None:
            first = now + 3  # Fixed raster/submit cost independent of mode.
            first_source = state.result.source
        if state.result.source != "prediction":
            return first - text_at, now - text_at, first_source
    raise AssertionError("synthetic subtitle never verified")


def scheduling(animate=False):
    texts = (TEXTS[0], TEXTS[1][:6], TEXTS[1][:12], TEXTS[1]) if animate else TEXTS
    images = tuple(strip(text=text) for text in texts)
    regions = tuple(locate(image) for image in images)
    assert all(region is not None for region in regions)
    areas = dict(zip(map(id, images), regions, strict=True))
    rect = Rect(0, 0, 2560, 1440)
    target = Target(1, 2, rect, rect, rect, "fixture", 96)
    print("Simulated text change to first display and OCR verification, P50/P95 (ms), n=100")
    with patch.object(pipeline, "locate", lambda image, _: areas[id(image)]):
        for index, (backend, read_ms, source_interval) in enumerate(BACKENDS):
            for predict, burst in ((False, True), (True, False), (True, True)):
                times = [
                    simulate(
                        images,
                        target,
                        index,
                        read_ms,
                        source_interval,
                        phase,
                        predict=predict,
                        burst=burst,
                        animate=animate,
                    )
                    for phase in range(100)
                ]
                first, confirmed, sources = zip(*times, strict=True)
                p50, p95 = percentiles(first)
                c50, c95 = percentiles(confirmed)
                print(
                    f"{backend:6s} predict={predict!s:5s} burst={burst!s:5s}  "
                    f"{p50:5.0f}/{p95:<5.0f} {c50:5.0f}/{c95:<5.0f}  "
                    f"predicted first {sources.count('prediction'):3d}%"
                )


def cpu_ocr(prewarm):
    images = tuple(strip(text=text) for text in TEXTS)
    regions = tuple(locate(image) for image in images)
    if prewarm:
        start = perf_counter()
        warmup()
        print(f"Background warmup: {(perf_counter() - start) * 1000:.0f} ms")
    times = []
    for index in range(21):
        i = index % len(images)
        start = perf_counter()
        reading = read_region(images[i], regions[i], with_name=False)
        times.append((perf_counter() - start) * 1000)
        assert reading.text == TEXTS[i], reading
    p50, p95 = percentiles(times[1:])
    print(f"First OCR: {times[0]:.0f} ms; warmed P50/P95: {p50:.0f}/{p95:.0f} ms (n=20)")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ocr", choices=("cold", "prewarm"))
    parser.add_argument("--visual", action="store_true", help="Measure gradual text changes")
    options = parser.parse_args()
    if options.ocr:
        cpu_ocr(options.ocr == "prewarm")
    else:
        scheduling(options.visual)
