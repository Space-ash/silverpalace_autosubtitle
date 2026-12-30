"""Observe the latest frame and keep at most one recognition task in flight."""

import logging
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, replace
from threading import Event, Thread
from time import perf_counter

from .detection import STABLE_SECONDS, Gate, locate
from .latency import EarlySource, Timing
from .model import Match
from .ocr import engine, warmup
from .reading import Reading, read_region
from .worker import Session, Snapshot

trace = logging.getLogger("spas.subtitle.pipeline")


@dataclass(frozen=True)
class Ticket:
    session: Session
    generation: int
    sequence: int
    timestamp: float
    timing: Timing | None = None

    @property
    def trace_id(self):
        return (
            f"session={self.session.generation} generation={self.generation} frame={self.sequence}"
        )


@dataclass(frozen=True)
class Result:
    ticket: Ticket
    reading: Reading
    match: Match | None
    ocr_ms: float
    match_ms: float
    timing: Timing | None = None


@dataclass(frozen=True)
class State:
    session: Session | None = None
    generation: int = 0
    status: str = "已暂停"
    result: Result | None = None
    discarded: int = 0
    observed_at: float = 0
    has_dialogue: bool = False


def evaluate(ticket, image, region, resolve, context, retry):
    start = perf_counter()
    cold = not engine.cache_info().currsize
    reading = read_region(image, region, enhance=retry, with_name=False)
    middle = perf_counter()
    recognized = middle
    match = resolve(reading, context) if resolve else None
    ocr = middle - start
    if region.speaker and match and (match.ambiguous or "场景" in match.reason):
        # Read the name only when it can change the outcome.
        before = perf_counter()
        name = read_region(image, replace(region, lines=(region.speaker,), speaker=None))
        recognized = perf_counter()
        ocr += recognized - before
        if name.confidence >= 0.9:
            reading = replace(reading, speaker=name.text)
            match = resolve(reading, context)
    end = perf_counter()
    ocr_ms, match_ms = ocr * 1000, (end - start - ocr) * 1000
    timing = ticket.timing
    if timing:
        timing = replace(
            timing,
            started_at=start,
            recognized_at=recognized,
            finished_at=end,
            ocr_ms=ocr_ms,
            match_ms=match_ms,
            cold=cold,
        )
    result = Result(ticket, reading, match, ocr_ms, match_ms, timing)
    trace.debug(
        "ocr_result %s confidence=%.3f speaker=%r text=%r text_id=%s match=%r",
        ticket.trace_id,
        reading.confidence,
        reading.speaker,
        reading.text,
        match.line.id if match and match.line else "-",
        match.reason if match else "-",
    )
    return result


class Pipeline:
    def __init__(self, pool, resolve=None, latency=None, wake=None):
        self.pool = pool
        self.resolve = resolve
        self.latency = latency
        self.wake = wake
        self.job = None
        self.ticket = None
        self.discarded = 0
        self.reset(None)

    def reset(self, session):
        trace.debug("session session=%s", session.generation if session else "-")
        self.session = session
        self.gate = Gate()
        self.frame = None
        self.region = None
        self.changed_at = self.detected_at = self.input_at = None
        self.outline_at = None
        self.stable_job_generation = None
        self.confirmed_at = None
        self.confirmations = 0
        self.speculated_generation = None
        self.context = None
        self.absence_since = None
        self.misses = 0
        self.state = State(
            session, status="等待画面" if session else "已暂停", discarded=self.discarded
        )

    def update(self, status, result=None):
        self.state = State(
            self.session,
            self.gate.generation,
            status,
            result,
            self.discarded,
            has_dialogue=self.gate.reference is not None,
        )

    def step(self, snap, now, *, can_submit=True):
        if snap.session != self.session:
            self.reset(snap.session)
        previous = self.gate.generation
        frame = (snap.sequence, snap.timestamp)
        ready = False
        if snap.image is None or not self.session or now - snap.timestamp > 2:
            self.frame = self.region = None
            self.gate.observe(None, now)
            self.update(snap.status)
        elif frame != self.frame:
            self.frame = frame
            self.region = locate(snap.image, self.session.target.client.h / 1440)
            ready = self.gate.observe(self.region, snap.timestamp)
            if self.region is None:
                self.update("未检测到居中对白")
            elif previous != self.gate.generation:
                self.outline_at = snap.captured_at or snap.timestamp
                if self.changed_at is None or self.stable_job_generation == previous:
                    # A prior generation already supplied a stable candidate.
                    # A new outline starts a fresh latency measurement even after a miss.
                    self.changed_at = self.outline_at
                    self.detected_at = perf_counter()
                    self.input_at = snap.input_at
                elif snap.input_at is not None:
                    self.input_at = snap.input_at
                self.update("等待文字稳定")
            elif (
                self.job is not None
                and self.confirmed_at is None
                and self.ticket.session == self.session
                and self.ticket.generation == self.gate.generation
                and snap.timestamp > self.ticket.timestamp
            ):
                self.confirmations += 1
                required_frames = 2 if self.ticket.timing.early_source == "input" else 1
                if not self.ticket.timing.speculative or (
                    self.confirmations >= required_frames
                    and snap.timestamp >= self.gate.stable_since + STABLE_SECONDS
                ):
                    self.confirmed_at = perf_counter()
        if previous != self.gate.generation:
            trace.debug(
                "generation session=%s generation=%d frame=%d region=%s",
                self.session.generation if self.session else "-",
                self.gate.generation,
                snap.sequence,
                self.gate.reference is not None,
            )
        if self.gate.reference is not None:
            self.absence_since = None
        elif self.absence_since is None:
            self.absence_since = now
        elif now - self.absence_since >= 2:
            self.context = None
        if self.gate.reference is None:
            self.changed_at = self.detected_at = self.input_at = None
        if self.job is not None and self.job.done():
            current = (
                self.ticket.session == self.session
                and self.ticket.generation == self.gate.generation
                and self.gate.reference is not None
            )
            # The recognition worker can finish before the required later captures.
            if current and self.confirmed_at is None:
                return self.state
            job, self.job = self.job, None
            error = job.exception()
            result = None if error else job.result()
            timing = result.timing if result else self.ticket.timing
            if timing is not None:
                timing = replace(timing, confirmed_at=self.confirmed_at)
            self.confirmed_at = None
            if not current:
                self.discarded += 1
                trace.debug("ocr_discard %s reason=obsolete", self.ticket.trace_id)
                self.record_discard(timing, "obsolete")
                self.update(self.state.status, self.state.result)
            elif self.ticket.timing.speculative and (
                error or not result.match or not result.match.line or result.match.score < 100
            ):
                self.record_discard(timing, "speculation_unconfirmed_by_ocr")
                self.discarded += 1
                self.gate.retry_without_speculation()
                self.update("使用稳定画面重识别")
            elif error:
                self.record_discard(timing, "error")
                self.update("识别失败 · " + type(error).__name__)
                self.gate.retry(now)
            else:
                result = replace(result, timing=timing)
                hit = result.match
                if hit and hit.line:
                    # Repeated dialogue is valid when the current generation is
                    # stable and a newer frame still agrees with its OCR ticket.
                    trace.debug(
                        "ocr_accept %s confirmed_frame=%d text_id=%s",
                        result.ticket.trace_id,
                        snap.sequence,
                        hit.line.id,
                    )
                    self.context = hit.scene
                    self.misses = 0
                    self.changed_at = self.detected_at = self.input_at = None
                else:
                    self.record_discard(timing, "unmatched")
                    self.misses += 1
                    if self.misses >= 2:
                        self.context = None
                    if (hit and hit.retry) or (not hit and result.reading.confidence < 0.85):
                        self.gate.retry(now)
                self.update(hit.reason if hit else "已识别", result)
        early_source = None
        if self.session and self.session.low_latency:
            ready = self.gate.ready(snap.timestamp)
            if (
                not ready
                and not self.gate.attempts
                and self.speculated_generation != self.gate.generation
            ):
                if self.gate.reference is not None and snap.boosted and snap.input_at is not None:
                    early_source = "input"
                elif self.gate.observations >= 2:
                    early_source = "visual"
        if (ready or early_source) and can_submit and self.job is None:
            self.submit(snap, early_source)
        return self.state

    def submit(self, snap, early_source: EarlySource | None):
        enhanced = self.gate.attempts > 0
        after_speculation = self.speculated_generation == self.gate.generation
        timing = Timing(
            changed_at=self.changed_at if self.changed_at is not None else snap.timestamp,
            detected_at=self.detected_at if self.detected_at is not None else perf_counter(),
            candidate_at=snap.timestamp,
            submitted_at=perf_counter(),
            input_at=self.input_at,
            read_ms=snap.read_ms,
            attempt=self.gate.attempts + 1 + int(after_speculation),
            early_source=early_source,
            outline_at=self.outline_at,
        )
        self.ticket = Ticket(
            self.session, self.gate.generation, snap.sequence, snap.timestamp, timing
        )
        trace.debug(
            "ocr_request %s attempt=%d early=%s", self.ticket.trace_id, timing.attempt, early_source
        )
        self.confirmed_at = None
        self.confirmations = 0
        if early_source:
            self.speculated_generation = self.gate.generation
            if self.latency is not None:
                self.latency.submitted_early(early_source)
        else:
            self.stable_job_generation = self.gate.generation
        self.gate.sent()
        self.update("识别中 · 等待后续画面确认" if early_source else "识别中")
        self.job = self.pool.submit(
            evaluate,
            self.ticket,
            snap.image,
            self.region,
            self.resolve,
            self.context,
            enhanced,
        )
        if self.wake is not None:
            self.job.add_done_callback(lambda _: self.wake())

    def record_discard(self, timing, reason):
        if timing is not None and self.latency is not None:
            self.latency.record(
                "discard", timing, perf_counter(), f"{self.ticket.trace_id} {reason}"
            )


class Listener(Thread):
    def __init__(self, worker, resolve=None, latency=None, *, low_latency=False, notify=None):
        super().__init__(name="dialogue")
        self.worker = worker
        self.resolve = resolve
        self.latency = latency
        self.low_latency = low_latency
        self.notify = notify
        self.stop_event = Event()
        self.latest = State()

    def warm_model(self):
        start = perf_counter()
        try:
            warmup()
        except Exception as exc:  # noqa: BLE001 - normal OCR retains its retry path
            trace.warning("OCR warmup failed: %s", type(exc).__name__)
        else:
            if self.latency is not None:
                self.latency.warmup((perf_counter() - start) * 1000)

    def run(self):
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr") as pool:
            wakeup = self.worker.frame_ready
            flow = Pipeline(
                pool, self.resolve, self.latency, wakeup.set if self.low_latency else None
            )
            warming = pool.submit(self.warm_model) if self.low_latency else None
            if warming is not None:
                warming.add_done_callback(lambda _: wakeup.set())
            last_notice = None
            while not self.stop_event.is_set():
                wakeup.clear()
                snap = self.worker.latest
                state = flow.step(
                    snap, perf_counter(), can_submit=warming is None or warming.done()
                )
                if self.worker.latest is snap:
                    self.latest = replace(state, observed_at=snap.timestamp)
                elif not state.result and self.worker.latest.session == state.session:
                    self.latest = state
                if self.notify is not None:
                    published = self.latest
                    notice = (published.session, published.generation, published.result)
                    if last_notice != notice:
                        last_notice = notice
                        self.notify()
                if self.low_latency:
                    wakeup.wait(0.25)
                else:
                    self.stop_event.wait(0.025 if snap.session else 0.1)
            if flow.job is not None:
                wait((flow.job,))
                flow.step(Snapshot(), perf_counter(), can_submit=False)
            if self.resolve is not None:
                pool.submit(self.resolve.close).result()

    def shutdown(self):
        self.stop_event.set()
        self.worker.frame_ready.set()
        self.join()
        self.latest = State()
