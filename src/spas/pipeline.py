"""Poll the existing latest-frame mailbox. Never queue a backlog of OCR jobs."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from threading import Event, Thread
from time import perf_counter

from .detection import Gate, locate
from .model import Match
from .reading import Reading, read_region
from .worker import Session


@dataclass(frozen=True)
class Ticket:
    session: Session
    generation: int
    sequence: int
    timestamp: float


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


def evaluate(ticket, image, region, resolve, context):
    start = perf_counter()
    reading = read_region(image, region)
    middle = perf_counter()
    match = resolve(reading, context) if resolve else None
    return Result(ticket, reading, match, (middle - start) * 1000, (perf_counter() - middle) * 1000)


class Pipeline:
    def __init__(self, pool, resolve=None):
        self.pool = pool
        self.resolve = resolve
        self.job = None
        self.ticket = None
        self.discarded = 0
        self.reset(None)

    def reset(self, session):
        self.session = session
        self.gate = Gate()
        self.sequence = -1
        self.context = None
        self.misses = 0
        self.state = State(
            session, status="等待画面" if session else "已暂停", discarded=self.discarded
        )

    def update(self, status, result=None):
        self.state = State(self.session, self.gate.generation, status, result, self.discarded)

    def step(self, snap, now):
        if snap.session != self.session:
            self.reset(snap.session)
        ready = False
        if snap.image is None or not self.session or now - snap.timestamp > 2:
            self.gate.observe(None, now)
            self.update(snap.status)
        elif snap.sequence != self.sequence:
            self.sequence = snap.sequence
            region = locate(snap.image)
            previous = self.gate.generation
            ready = self.gate.observe(region, snap.timestamp)
            if region is None:
                self.update("未检测到居中对白")
            elif previous != self.gate.generation:
                self.update("等待文字稳定")
        if self.job is not None and self.job.done():
            job, self.job = self.job, None
            if (
                self.ticket.session != self.session
                or self.ticket.generation != self.gate.generation
                or self.gate.reference is None
            ):
                self.discarded += 1
                self.update(self.state.status, self.state.result)
            elif job.exception():
                self.update("识别失败 · " + type(job.exception()).__name__)
                self.gate.retry(now)
            else:
                result = job.result()
                hit = result.match
                if hit and hit.line:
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
            self.gate.sent()
            self.update("识别中")
            self.job = self.pool.submit(
                evaluate, self.ticket, snap.image, region, self.resolve, self.context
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
                if self.worker.latest.session == state.session:
                    self.latest = state
                self.stop_event.wait(0.025 if snap.session else 0.1)
            if self.resolve is not None:
                pool.submit(self.resolve.close).result()

    def shutdown(self):
        self.stop_event.set()
        self.join()
        self.latest = State()
