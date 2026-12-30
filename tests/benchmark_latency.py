"""Offline comparison of scheduling and CPU OCR using synthetic dialogue."""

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
from spas.model import Line, Match
from spas.ocr import warmup
from spas.pipeline import Pipeline, Result
from spas.reading import Reading, read_region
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
    def __init__(self, images):
        self.images = images
        self.now = 0
        self.pending = None

    def submit(self, _, ticket, image, *_args):
        assert self.pending is None
        line = int(image is self.images[1])
        hit = Match("精确匹配", 100, Line(str(line), TEXTS[line], f"Fixture {line}"))
        timing = replace(
            ticket.timing,
            started_at=self.now / 1000,
            recognized_at=(self.now + 223) / 1000,
            finished_at=(self.now + 224) / 1000,
            ocr_ms=223,
            match_ms=1,
        )
        future = Future()
        result = Result(ticket, Reading(TEXTS[line], 0.98), hit, 223, 1, timing)
        self.pending = self.now + 224, future, result
        return future

    def complete(self):
        if self.pending is None or self.now < self.pending[0]:
            return False
        _, future, result = self.pending
        self.pending = None
        future.set_result(result)
        return True


def simulate(images, target, backend, read_ms, source_interval, phase, mode):
    accelerated = mode != "baseline"
    notify = mode == "full"
    session = Session(target, backend, 1, notify)
    pool = TimedOCR(images)
    flow = Pipeline(pool)
    advance_at = 1000 + phase
    text_at = advance_at + 40
    due = 0
    source_at = -1
    pending = state = None
    snap = Snapshot(session)
    examined_at = 0
    for now in range(1900):
        pool.now = now
        if accelerated and now == advance_at:
            due = now
        frame_ready = False
        if pending is not None and now == pending[0]:
            _, captured, burst = pending
            line = int(captured >= text_at)
            snap = Snapshot(
                session,
                snap.sequence + 1,
                timestamp=now / 1000,
                read_ms=read_ms,
                image=images[line],
                input_at=advance_at / 1000 if advance_at <= captured <= advance_at + 500 else None,
                boosted=burst,
                captured_at=captured / 1000,
            )
            pending = None
            frame_ready = True
        if pending is None and now >= due:
            burst = accelerated and advance_at <= now < advance_at + BURST_SECONDS * 1000
            due = now + round((BURST_INTERVAL if burst else BASE_INTERVAL) * 1000)
            captured = now // source_interval * source_interval if source_interval else now
            if captured > source_at:
                pending = (now + read_ms, captured, burst)
                source_at = captured
        ocr_ready = pool.complete()
        process = (frame_ready or ocr_ready) if notify else now % 25 == 0
        if process:
            state = flow.step(snap, now / 1000)
            examined_at = snap.timestamp
        ui_ready = process if notify else now % 40 == 0
        if (
            ui_ready
            and state
            and state.result
            and state.result.match.line.id == "1"
            and examined_at >= snap.timestamp
        ):
            shown = now + 3  # fixed raster/submit cost in the simulated schedule
            return shown - advance_at, shown - state.result.timing.changed_at * 1000
    raise AssertionError("synthetic subtitle never appeared")


def scheduling():
    images = tuple(strip(text=text) for text in TEXTS)
    regions = tuple(locate(image) for image in images)
    assert all(region is not None for region in regions)
    rect = Rect(0, 0, 2560, 1440)
    target = Target(1, 2, rect, rect, rect, "fixture", 96)
    with patch.object(pipeline, "locate", lambda image, _: regions[int(image is images[1])]):
        print("Backend / mode        input P50/P95   detected frame P50/P95 (ms, n=100)")
        for index, (backend, read_ms, source_interval) in enumerate(BACKENDS):
            for mode in ("baseline", "burst", "full"):
                times = [
                    simulate(images, target, index, read_ms, source_interval, phase, mode)
                    for phase in range(100)
                ]
                presses, changes = zip(*times, strict=True)
                p50, p95 = percentiles(presses)
                c50, c95 = percentiles(changes)
                print(f"{backend:7s} {mode:9s} {p50:6.0f}/{p95:<6.0f}   {c50:6.0f}/{c95:<6.0f}")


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
    options = parser.parse_args()
    if options.ocr:
        cpu_ocr(options.ocr == "prewarm")
    else:
        scheduling()
