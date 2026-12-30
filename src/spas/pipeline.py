"""Poll the existing latest-frame mailbox. Never queue a backlog of OCR jobs."""

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from threading import Event, Thread
from time import perf_counter

from .detection import Gate, locate
from .model import Match
from .reading import Reading, read_region
from .worker import Session

trace = logging.getLogger("spas.subtitle.pipeline")


@dataclass(frozen=True)
class Ticket:
    session: Session
    generation: int
    sequence: int
    timestamp: float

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


@dataclass(frozen=True)
class State:
    session: Session | None = None
    generation: int = 0
    status: str = "已暂停"
    result: Result | None = None
    discarded: int = 0
    observed_at: float = 0


def evaluate(ticket, image, region, resolve, context, retry):
    start = perf_counter()
    reading = read_region(image, region, enhance=retry, with_name=False)
    middle = perf_counter()
    match = resolve(reading, context) if resolve else None
    ocr = middle - start
    if region.speaker and match and (match.ambiguous or "场景" in match.reason):
        # Read the name only when it can change the outcome.
        before = perf_counter()
        name = read_region(image, replace(region, lines=(region.speaker,), speaker=None))
        ocr += perf_counter() - before
        if name.confidence >= 0.9:
            reading = replace(reading, speaker=name.text)
            match = resolve(reading, context)
    result = Result(ticket, reading, match, ocr * 1000, (perf_counter() - start - ocr) * 1000)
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
    def __init__(self, pool, resolve=None):
        self.pool = pool
        self.resolve = resolve
        self.job = None
        self.ticket = None
        self.discarded = 0
        self.reset(None)

    def reset(self, session):
        trace.debug("session session=%s", session.generation if session else "-")
        self.session = session
        self.gate = Gate()
        self.frame = None
        self.context = None
        self.retired = None
        self.absence_since = None
        self.misses = 0
        self.state = State(
            session, status="等待画面" if session else "已暂停", discarded=self.discarded
        )

    def update(self, status, result=None):
        self.state = State(self.session, self.gate.generation, status, result, self.discarded)

    def step(self, snap, now):
        if snap.session != self.session:
            self.reset(snap.session)
        previous_result = self.state.result
        previous = self.gate.generation
        frame = (snap.sequence, snap.timestamp)
        ready = False
        if snap.image is None or not self.session or now - snap.timestamp > 2:
            self.gate.observe(None, now)
            self.update(snap.status)
        elif frame != self.frame:
            self.frame = frame
            region = locate(snap.image, self.session.target.client.h / 1440)
            ready = self.gate.observe(region, snap.timestamp)
            if region is None:
                self.update("未检测到居中对白")
            elif previous != self.gate.generation:
                self.update("等待文字稳定")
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
        if (
            previous_result
            and previous_result.match
            and previous_result.match.line
            and not self.state.result
        ):
            self.retired = previous_result.match.line
        if self.job is not None and self.job.done():
            # A fast recognizer may finish before the next captured frame.
            # Only display after at least one subsequent observation agrees.
            if (
                self.ticket.session == self.session
                and self.ticket.generation == self.gate.generation
                and snap.timestamp <= self.ticket.timestamp
            ):
                return self.state
            job, self.job = self.job, None
            if (
                self.ticket.session != self.session
                or self.ticket.generation != self.gate.generation
                or self.gate.reference is None
            ):
                self.discarded += 1
                trace.debug("ocr_discard %s reason=obsolete", self.ticket.trace_id)
                self.update(self.state.status, self.state.result)
            elif job.exception():
                self.update("识别失败 · " + type(job.exception()).__name__)
                self.gate.retry(now)
            else:
                result = job.result()
                hit = result.match
                if hit and hit.line:
                    if self.retired and (
                        hit.line.id == self.retired.id or hit.line.en == self.retired.en
                    ):
                        # A successful OCR result for the retired line can
                        # still be a fade-out or an unfinished transition.
                        self.discarded += 1
                        trace.debug("ocr_discard %s reason=retired", self.ticket.trace_id)
                        self.update("已撤下的旧句，等待新对白")
                        return self.state
                    trace.debug(
                        "ocr_accept %s confirmed_frame=%d text_id=%s",
                        result.ticket.trace_id,
                        snap.sequence,
                        hit.line.id,
                    )
                    self.context = hit.scene
                    self.misses = 0
                else:
                    self.misses += 1
                    if self.misses >= 2:
                        self.context = None
                    if (hit and hit.retry) or (not hit and result.reading.confidence < 0.85):
                        self.gate.retry(now)
                self.update(hit.reason if hit else "已识别", result)
        if ready and self.job is None:
            self.ticket = Ticket(self.session, self.gate.generation, snap.sequence, snap.timestamp)
            trace.debug("ocr_request %s attempt=%d", self.ticket.trace_id, self.gate.attempts + 1)
            self.gate.sent()
            self.update("识别中")
            self.job = self.pool.submit(
                evaluate,
                self.ticket,
                snap.image,
                region,
                self.resolve,
                self.context,
                self.gate.attempts > 1,
            )
        return self.state


class Listener(Thread):
    def __init__(self, worker, resolve=None):
        super().__init__(name="dialogue")
        self.worker = worker
        self.resolve = resolve
        self.stop_event = Event()
        self.latest = State()

    def run(self):
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="ocr") as pool:
            flow = Pipeline(pool, self.resolve)
            while not self.stop_event.is_set():
                snap = self.worker.latest
                state = flow.step(snap, perf_counter())
                if self.worker.latest is snap:
                    self.latest = replace(state, observed_at=snap.timestamp)
                elif not state.result and self.worker.latest.session == state.session:
                    self.latest = state
                self.stop_event.wait(0.025 if snap.session else 0.1)
            if self.resolve is not None:
                pool.submit(self.resolve.close).result()

    def shutdown(self):
        self.stop_event.set()
        self.join()
        self.latest = State()
