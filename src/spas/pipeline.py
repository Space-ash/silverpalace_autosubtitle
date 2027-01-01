"""Observe the latest frame and keep at most one recognition task in flight."""

import logging
import unicodedata
from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass, field, replace
from enum import StrEnum
from threading import Event, Thread
from time import perf_counter

from .detection import (
    STABLE_SECONDS,
    Gate,
    Region,
    VisualChange,
    body_changed,
    locate,
    outline_progresses,
    retains_body,
    same,
    same_speaker,
    speaker_shape,
)
from .dialogue_tracker import Context, DialogueTracker, StoryStatus, reliable
from .latency import EarlySource, Timing
from .matcher import speaker_aliases, speaker_key
from .model import Match, normalize
from .ocr import engine, warmup
from .reading import Reading, read_region
from .story_graph import Kind
from .worker import Session, Snapshot

trace = logging.getLogger("spas.subtitle.pipeline")
VERIFY_SECONDS = 0.9
HANDOFF_SECONDS = 0.25
LOCK_SECONDS = 0.23


@dataclass(frozen=True)
class Ticket:
    session: Session
    generation: int
    sequence: int
    timestamp: float
    timing: Timing | None = None
    stream: int = 0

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
    source: str = "ocr"
    presentation: Ticket | None = None
    scene: dict | None = None
    prediction_ticket: Ticket | None = None

    @property
    def display_ticket(self):
        return self.presentation or self.ticket


@dataclass(frozen=True)
class State:
    session: Session | None = None
    generation: int = 0
    status: str = "已暂停"
    result: Result | None = None
    discarded: int = 0
    observed_at: float = 0
    has_dialogue: bool = False
    stream: int = 0
    story: StoryStatus = field(default_factory=StoryStatus)
    display: Result | None = None
    published_at: float | None = None


@dataclass(frozen=True)
class ConfirmedCaption:
    result: Result
    outline: Region


@dataclass(frozen=True)
class PendingPrediction:
    ticket: Ticket
    region: Region
    deadline: float
    handing_off: bool = False


class Verification(StrEnum):
    CONFIRMED = "correct"
    SAME_AS_PREVIOUS = "same_as_previous"
    CORRECTED = "corrected"
    UNCERTAIN = "uncertain"
    TIMEOUT = "timeout"


def same_line(a, b):
    return (
        normalize(a.zh) == normalize(b.zh)
        and a.en == b.en
        and (not a.speaker_id or not b.speaker_id or a.speaker_id == b.speaker_id)
    )


def evaluate(ticket, image, region, resolve, context, retry):
    start = perf_counter()
    cold = not engine.cache_info().currsize
    reading = read_region(image, region, enhance=retry, with_name=False)
    middle = perf_counter()
    recognized = middle
    match = resolve(reading, context) if resolve else None
    complete = reading
    if resolve and (not match or not match.line) and (clean := reading.without_noise()):
        candidate = resolve(clean, context)
        if reliable(candidate, clean):
            reading, match = clean, candidate
    ocr = middle - start
    if region.speaker and match and (match.ambiguous or match.needs_speaker):
        # Read the name only when it can change the outcome.
        before = perf_counter()
        name = read_region(image, replace(region, lines=(region.speaker,), speaker=None))
        recognized = perf_counter()
        ocr += recognized - before
        if name.confidence >= 0.9:
            named = replace(reading, speaker=name.text)
            match = resolve(named, context)
            reading = named
            if named.noise_removed and not reliable(match, named):
                reading = replace(complete, speaker=name.text)
                match = resolve(reading, context)
    if (
        region.clipped
        and match
        and match.line
        and (reading.noise_removed or not reliable(match, reading))
    ):
        match = Match("对白触及识别区域边界 · 等待完整画面", retry=True)
    loader = getattr(resolve, "load_scene", None)
    scene = (
        loader(match.position) if loader and reliable(match, reading) and match.position else None
    )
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
    result = Result(ticket, reading, match, ocr_ms, match_ms, timing, scene=scene)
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


def discard_reason(result):
    hit = result.match
    if result.reading.confidence < 0.80 or (hit and hit.reason == "OCR 置信度不足"):
        return "low_confidence"
    if hit and (hit.ambiguous or "冲突" in hit.reason or hit.reason == "相似候选分差不足"):
        return "conflict"
    return "unmatched"


def expected_body_width(region, old_text, expected_text):
    def units(text):
        return sum(
            1 if unicodedata.east_asian_width(ch) in "FW" else 0.55 for ch in normalize(text)
        )

    previous, expected = units(old_text), units(expected_text)
    if min(previous, expected) < 6:
        return None
    width = sum(right - left for left, _, right, _ in region.lines)
    return width / previous * expected


class Pipeline:
    def __init__(
        self,
        pool,
        resolve=None,
        latency=None,
        wake=None,
        *,
        predict=False,
        burst=None,
        fast_single=False,
    ):
        self.pool = pool
        self.fast_single = fast_single
        self.resolve = resolve
        self.latency = latency
        self.wake = wake
        self.predict = predict
        self.burst = burst
        self.configured_player = getattr(resolve, "player", "")
        self.tracker = DialogueTracker(self.configured_player, getattr(resolve, "gender", ""))
        self.pending = None
        self.job = None
        self.ticket = None
        self.discarded = 0
        self.turn_events = set()
        self.session = None
        self.reset(None, 0, 0)

    def reset(self, session, stream, now):
        self.finish_prediction(
            "unverified", now, "session" if session != self.session else "stream"
        )
        self.invalidate_position()
        self.turn_events.clear()
        trace.debug("session session=%s", session.generation if session else "-")
        self.session = session
        self.stream = stream
        self.gate = Gate()
        self.visual = VisualChange()
        self.confirmed = self.display = None
        self.old_present = self.caption_erased = self.suppress_prediction = False
        self.different_since = None
        self.cleared_at = None
        self.body_width = None
        self.speakers = {}
        self.turn_prediction = None
        self.frame = None
        self.region = None
        self.changed_at = self.detected_at = None
        self.outline_at = None
        self.stable_job_generation = None
        self.confirmed_at = None
        self.speculated_generation = None
        self.absence_since = None
        self.state = State(
            session,
            status="等待画面" if session else "已暂停",
            discarded=self.discarded,
            stream=stream,
        )

    def turn_event(self, reason):
        if self.latency and reason not in self.turn_events:
            self.latency.turn_event(reason)
            self.turn_events.add(reason)

    def invalidate_position(self, *, keep_scene=False):
        if self.tracker.confirmed_node:
            self.turn_event("position_lost")
        if keep_scene:
            self.tracker.suspend()
        else:
            self.tracker.invalidate()

    def update_pending_outline(self, snap, now):
        ticket = self.pending.ticket
        if (
            not self.pending.handing_off
            and not self.old_present
            and self.region is not None
            and snap.timestamp - ticket.timestamp <= self.visual.WINDOW
            and outline_progresses(self.pending.region, self.region)
            and body_changed(self.visual.reference, self.region)
        ):
            self.pending = replace(self.pending, region=self.region)
            new_ticket = replace(
                ticket,
                generation=self.gate.generation,
                sequence=snap.sequence,
                timestamp=snap.timestamp,
            )
            self.turn_prediction = (self.gate.generation, ticket)
            return replace(self.state.result, ticket=new_ticket, presentation=ticket)
        reason = "text_disappeared" if self.region is None else "outline_changed"
        self.finish_prediction("unverified", now, reason)
        self.restore_or_retire_prediction()
        return None

    def prediction_deadline(self, now):
        pending = self.pending
        if not pending or now < pending.deadline:
            return
        hard_deadline = pending.deadline + HANDOFF_SECONDS
        if (
            not pending.handing_off
            and now < hard_deadline
            and not self.old_present
            and same(pending.region, self.region)
        ):
            self.pending = replace(pending, deadline=hard_deadline, handing_off=True)
            if self.latency:
                self.latency.turn_event("handoff_started")
            self.gate.retry_without_speculation()
            self.update("预测超时 · 等待 OCR 交接", self.display)
            return
        self.finish_prediction(Verification.TIMEOUT, now, "timeout")
        self.restore_or_retire_prediction()
        if not pending.handing_off:
            self.gate.retry_without_speculation()
        self.update("预测验证超时 · 等待 OCR")

    def restore_or_retire_prediction(self):
        self.suppress_prediction = True
        if self.old_present and self.confirmed and not self.caption_erased:
            self.display = self.confirmed.result
        else:
            self.display = None
            self.caption_erased = True
            self.invalidate_position(keep_scene=True)

    def maintain_caption(self, now):
        if not self.confirmed or self.pending or self.caption_erased:
            return
        if self.old_present:
            self.different_since = None
        elif self.different_since is None:
            self.different_since = now
        # A brief dropout or a speculative contour alone never clears a caption.
        if (
            self.different_since is not None
            and now - self.different_since >= LOCK_SECONDS
            and (self.region is None or (self.visual.fired and self.gate.observations >= 2))
        ):
            self.display = None
            self.caption_erased = True
            self.cleared_at = now
            self.turn_event("caption_cleared")
            if self.latency and self.latency.detailed:
                last = self.confirmed.result
                self.latency.event(
                    "lock_expired", ticket=last.ticket, caption=last.match.line.id, at=now
                )
        elif self.different_since is not None or self.visual.reference is not self.gate.reference:
            self.turn_event("caption_held")

    def measure_turn_context(self):
        story = self.tracker.status()
        if story.confirmed and story.confirmed.kind == story.next_kind == Kind.LINEAR:
            self.turn_event("unique_successor")
        elif self.tracker.context is None:
            self.turn_event("no_context")
        elif self.tracker.confirmed_node is None:
            self.turn_event("position_unresolved")
        elif story.next_kind in (Kind.CHOICE, Kind.BRANCH, Kind.CONDITION):
            self.turn_event("branch_blocked")
        else:
            self.turn_event("other_boundary")

    def update(self, status, result=None):
        self.state = State(
            self.session,
            self.gate.generation,
            status,
            result,
            self.discarded,
            has_dialogue=self.gate.reference is not None,
            stream=self.stream,
            story=self.tracker.status(),
            display=self.display,
        )

    def step(self, snap, now, *, can_submit=True):
        if (snap.session, snap.stream) != (self.session, self.stream):
            self.reset(snap.session, snap.stream, now)
        previous = self.gate.generation
        frame = (snap.sequence, snap.timestamp)
        visual_change = None
        continuing_prediction = None
        if snap.image is None or not self.session or now - snap.timestamp > 2:
            self.frame = self.region = None
            self.gate.observe(None, now)
            self.finish_prediction("unverified", now, "capture")
            self.confirmed = self.display = None
            self.cleared_at = None
            self.old_present = False
            self.invalidate_position()
            self.visual.anchor(None)
            self.update(snap.status)
        elif frame != self.frame:
            self.frame = frame
            scale = self.session.target.client.h / 1440
            self.region = (
                locate(snap.image, scale, fast_single=True, prior=self.region)
                if self.fast_single
                else locate(snap.image, scale)
            )
            self.gate.observe(self.region, snap.timestamp)
            self.old_present = bool(
                self.confirmed
                and (
                    self.confirmed.outline is self.gate.reference
                    or retains_body(self.confirmed.outline, self.region, snap.image, scale)
                )
            )
            if (self.region and self.region.rejected_rows) or (
                self.region is None and (self.pending or self.visual.candidate is not None)
            ):
                self.turn_event("detection_noise")
            if previous != self.gate.generation:
                if self.region is None:
                    self.turn_event("text_disappeared")
                elif not self.pending:
                    self.measure_turn_context()
            if self.pending and previous != self.gate.generation:
                continuing_prediction = self.update_pending_outline(snap, now)
                if continuing_prediction:
                    self.display = continuing_prediction
            elif self.pending and self.old_present:
                self.finish_prediction("unverified", now, "old_body_returned")
                self.restore_or_retire_prediction()
                self.update("检测到原句轮廓 · 等待 OCR")
            elif (
                self.pending
                and self.pending.handing_off
                and not same(self.pending.region, self.region)
            ):
                self.finish_prediction("unverified", now, "outline_changed")
                self.restore_or_retire_prediction()
                self.update("交接画面已变化 · 等待 OCR")
            if self.old_present and self.visual.reference is not self.gate.reference:
                if body_changed(self.visual.reference, self.region):
                    self.turn_event("old_body_blocked")
                if self.visual.candidate is not None:
                    self.visual.unstable = self.visual.blocked = True
            elif self.visual.reference is not self.gate.reference:
                captured_at = snap.captured_at if snap.captured_at is not None else snap.timestamp
                burst, visual_change = self.visual.observe(
                    self.region, captured_at, 0.72 * (self.body_width or 0)
                )
                if self.visual.unstable:
                    self.turn_event("visual_unstable")
                if burst and self.burst:
                    self.burst(self.session, now)
            if self.region is None:
                self.update("未检测到居中对白")
            elif previous != self.gate.generation:
                self.outline_at = snap.captured_at or snap.timestamp
                if self.changed_at is None or self.stable_job_generation == previous:
                    # A prior generation already supplied a stable candidate.
                    # A new outline starts a fresh latency measurement even after a miss.
                    self.changed_at = self.outline_at
                    self.detected_at = perf_counter()
                self.update("等待文字稳定", continuing_prediction)
            elif (
                self.job is not None
                and self.confirmed_at is None
                and self.current_ticket()
                and snap.sequence > self.ticket.sequence
                and snap.timestamp > self.ticket.timestamp
                and (
                    not self.ticket.timing.speculative
                    or snap.timestamp >= self.gate.stable_since + STABLE_SECONDS
                )
            ):
                self.confirmed_at = perf_counter()
            self.maintain_caption(now)
            if self.state.display is not self.display:
                self.update(self.state.status, self.state.result)
        if previous != self.gate.generation:
            if self.latency:
                self.latency.turn_event("ocr_generations")
                if self.latency.detailed and self.session:
                    self.latency.event(
                        "outline",
                        frame=(
                            self.session.generation,
                            self.stream,
                            self.gate.generation,
                            snap.sequence,
                        ),
                        at=snap.timestamp,
                        reason="visible" if self.region else "missing",
                    )
            trace.debug(
                "generation session=%s generation=%d frame=%d region=%s",
                self.session.generation if self.session else "-",
                self.gate.generation,
                snap.sequence,
                self.gate.reference is not None,
            )
        if self.gate.reference is not None or self.old_present:
            self.absence_since = None
        elif self.absence_since is None:
            self.absence_since = now
        elif now - self.absence_since >= 2:
            context = self.tracker.context
            if not (context and (context.branches or context.options)):
                self.invalidate_position()
                self.visual.anchor(None)
                self.update(self.state.status)
        if self.gate.reference is None:
            self.changed_at = self.detected_at = None
        if visual_change is not None:
            self.try_prediction(snap, now, visual_change)
        current = self.job is not None and self.current_ticket()
        # Completed OCR wins over a deadline when its newer frame has already confirmed it.
        if (
            self.job is not None
            and self.job.done()
            and (not current or self.confirmed_at is not None)
        ):
            job, self.job = self.job, None
            error = job.exception()
            result = None if error else job.result()
            verification = (
                self.verifies_new_line(result) if current and self.pending and result else None
            )
            timing = result.timing if result else self.ticket.timing
            if timing is not None:
                timing = replace(timing, confirmed_at=self.confirmed_at)
            self.confirmed_at = None
            if not current or snap.sequence <= self.ticket.sequence:
                self.discarded += 1
                trace.debug("ocr_discard %s reason=obsolete", self.ticket.trace_id)
                self.record_discard(timing, "obsolete")
                self.update(self.state.status, self.state.result)
            elif (
                self.ticket.timing.speculative
                and verification != Verification.SAME_AS_PREVIOUS
                and (
                    error
                    or not result.match
                    or (
                        not result.match.choice_visible
                        and (not result.match.line or result.match.score < 100)
                    )
                )
            ):
                self.record_discard(
                    timing,
                    "error" if error else discard_reason(result),
                    validating=bool(self.pending),
                )
                self.discarded += 1
                self.gate.retry_without_speculation()
                self.update("使用稳定画面重识别", self.state.result if self.pending else None)
            elif error:
                self.record_discard(timing, "error")
                self.update(
                    "识别失败 · " + type(error).__name__,
                    self.state.result if self.pending else None,
                )
                self.gate.retry(now)
            elif verification == Verification.UNCERTAIN:
                self.record_discard(timing, discard_reason(result), validating=True)
                self.gate.retry(now)
                self.update("预测待验证 · 等待清晰 OCR", self.state.result)
            else:
                self.accept(replace(result, timing=timing), snap, now, verification)
        self.prediction_deadline(now)
        early_source = None
        ready = False
        if self.session and self.region is not None and not self.region.incomplete:
            ready = self.gate.ready(snap.timestamp)
            if (
                not ready
                and not self.gate.attempts
                and self.speculated_generation != self.gate.generation
                and self.gate.observations >= 2
            ):
                early_source = "visual"
        if (ready or early_source) and can_submit and self.job is None:
            self.submit(snap, early_source)
        return self.state

    def current_ticket(self):
        return (
            self.ticket.session == self.session
            and self.ticket.stream == self.stream
            and self.ticket.generation == self.gate.generation
            and self.gate.reference is not None
        )

    def submit(self, snap, early_source: EarlySource | None):
        enhanced = self.gate.attempts > 0
        after_speculation = self.speculated_generation == self.gate.generation
        timing = Timing(
            changed_at=self.changed_at if self.changed_at is not None else snap.timestamp,
            detected_at=self.detected_at if self.detected_at is not None else perf_counter(),
            candidate_at=snap.timestamp,
            submitted_at=perf_counter(),
            read_ms=snap.read_ms,
            attempt=self.gate.attempts + 1 + int(after_speculation),
            early_source=early_source,
            outline_at=self.outline_at,
        )
        self.ticket = Ticket(
            self.session, self.gate.generation, snap.sequence, snap.timestamp, timing, self.stream
        )
        trace.debug(
            "ocr_request %s attempt=%d early=%s", self.ticket.trace_id, timing.attempt, early_source
        )
        self.confirmed_at = None
        if early_source:
            self.speculated_generation = self.gate.generation
            if self.latency is not None:
                self.latency.submitted_early(early_source)
        else:
            self.stable_job_generation = self.gate.generation
        self.gate.sent()
        status = "识别中 · 等待后续画面确认" if early_source else "识别中"
        if self.pending and self.pending.handing_off:
            status = "预测超时 · 等待 OCR 交接"
        self.update(status, self.state.result if self.pending else None)
        context = self.tracker.context
        if not self.configured_player and self.tracker.player:
            context = replace(context or Context(None, trusted=False), player=self.tracker.player)
        self.job = self.pool.submit(
            evaluate,
            self.ticket,
            snap.image,
            self.region,
            self.resolve,
            context,
            enhanced,
        )
        if self.wake is not None:
            self.job.add_done_callback(lambda _: self.wake())

    def try_prediction(self, snap, now, changed_at):
        following = self.tracker.eligible()
        if (
            not following
            or not self.confirmed
            or self.old_present
            or self.suppress_prediction
            or self.region.incomplete
            or self.region.clipped
        ):
            return
        if self.prediction_conflicts(following):
            self.turn_event("shape_conflict")
            return
        if self.latency:
            self.latency.prediction_eligible()
        if not self.predict or (self.job and self.job.done() and self.confirmed_at is not None):
            return
        timing = Timing(
            changed_at,
            self.detected_at or now,
            snap.timestamp,
            now,
            read_ms=snap.read_ms,
            outline_at=self.outline_at,
        )
        ticket = Ticket(
            self.session, self.gate.generation, snap.sequence, snap.timestamp, timing, self.stream
        )
        self.pending = PendingPrediction(ticket, self.region, now + VERIFY_SECONDS)
        self.turn_prediction = (self.gate.generation, ticket)
        self.tracker.predicted_node = following
        if self.latency:
            self.latency.prediction_started()
            if self.latency.detailed:
                self.latency.event(
                    "prediction_start", ticket=ticket, caption=following.line.id, at=now
                )
        hit = Match("单线预测 · 待 OCR 验证", line=following.line, position=following.position)
        result = Result(ticket, Reading("", 0), hit, 0, 0, timing, source="prediction")
        self.display = result
        trace.debug("prediction %s position=%s", ticket.trace_id, following.position)
        self.update(hit.reason, result)

    def finish_prediction(self, outcome, now, reason=None):
        if self.pending:
            ticket = self.pending.ticket
            predicted = self.tracker.predicted_node
            self.pending = None
            self.tracker.predicted_node = None
            trace.debug("prediction_%s %s", outcome, ticket.trace_id)
            if self.latency:
                category = "unverified" if outcome == Verification.TIMEOUT else outcome
                self.latency.prediction_finished(ticket, category, now, reason)
                if self.latency.detailed:
                    self.latency.event(
                        "prediction_end",
                        ticket=ticket,
                        at=now,
                        caption=predicted.line.id if predicted else None,
                        reason=reason or category,
                    )

    def prediction_conflicts(self, following):
        width = sum(right - left for left, _, right, _ in self.region.lines)
        if self.body_width and (
            width > 1.50 * self.body_width
            or (len(self.region.lines) > 1 and self.body_width < 0.33 * self.region.mask.shape[1])
        ):
            return True
        old_id = self.confirmed.result.match.line.speaker_id
        expected_id = following.line.speaker_id
        if old_id and expected_id and old_id != expected_id:
            observed = speaker_shape(self.region)
            return any(
                other_id != expected_id and same_speaker(observed, shape)
                for other_id, shape in self.speakers.items()
            )
        return False

    def verifies_new_line(self, result):
        previous = self.confirmed.result
        if not reliable(result.match, result.reading):
            reading = result.reading
            if (
                reliable(previous.match, previous.reading)
                and 0.94 <= reading.confidence <= 1
                and normalize(reading.text) == normalize(previous.match.line.zh)
                and (
                    not reading.speaker
                    or speaker_key(reading.speaker)
                    in speaker_aliases(
                        previous.match.line, self.tracker.player, self.tracker.gender
                    )
                )
            ):
                return Verification.SAME_AS_PREVIOUS
            return Verification.UNCERTAIN
        if same_line(previous.match.line, result.match.line):
            return Verification.SAME_AS_PREVIOUS
        if same_line(self.tracker.predicted_node.line, result.match.line):
            return Verification.CONFIRMED
        return Verification.CORRECTED

    def accept(self, result, snap, now, verification=None):
        if verification == Verification.SAME_AS_PREVIOUS and not reliable(
            result.match, result.reading
        ):
            result = replace(result, match=self.confirmed.result.match, scene=self.tracker.scene)
        hit = result.match
        if result.reading.noise_removed:
            self.turn_event("detection_noise")
        if hit and hit.line:
            previous = self.confirmed
            same_caption = bool(previous and same_line(previous.result.match.line, hit.line))
            if self.pending:
                ticket = self.pending.ticket
                if self.pending.handing_off and self.latency:
                    self.latency.turn_event("handoff_completed")
                    if self.display.match.line.en == hit.line.en:
                        self.latency.turn_event("handoff_same_english")
                outcome = verification
                self.finish_prediction(outcome, now)
                source = {
                    Verification.CONFIRMED: "verified",
                    Verification.CORRECTED: "correction",
                    Verification.SAME_AS_PREVIOUS: "restored",
                }[outcome]
                if outcome == Verification.SAME_AS_PREVIOUS:
                    self.suppress_prediction = True
                result = replace(
                    result,
                    source=source,
                    presentation=ticket if outcome == Verification.CONFIRMED else None,
                    prediction_ticket=ticket,
                    timing=replace(result.timing, changed_at=ticket.timing.changed_at)
                    if result.timing
                    else None,
                )
            elif self.turn_prediction:
                generation, ticket = self.turn_prediction
                if generation == result.ticket.generation:
                    result = replace(result, prediction_ticket=ticket)
            self.turn_prediction = None
            trusted = reliable(hit, result.reading)
            if trusted and hit.inferred_player and not self.tracker.player:
                self.tracker.player = hit.inferred_player
            if trusted and (hit.position or hit.scene_key):
                self.tracker.confirm(hit.position, result.scene or {}, hit.scene_key)
            else:
                self.invalidate_position(keep_scene=True)
            if self.tracker.confirmed_node and (not same_caption or self.caption_erased):
                self.turn_event("position_confirmed")
            self.turn_events.clear()
            anchor = self.gate.reference
            if result.reading.noise_removed:
                body = next(
                    row.box for row in result.reading.rows if row.text == result.reading.text
                )
                anchor = replace(anchor, lines=(body,))
            self.visual.anchor(anchor)
            if same_caption and not self.caption_erased:
                result = replace(result, presentation=previous.result.display_ticket)
            else:
                if not same_caption:
                    self.suppress_prediction = False
                unexpected_clear = (
                    same_caption
                    and trusted
                    and self.cleared_at is not None
                    and now - self.cleared_at <= 1.0
                    and previous.result.match.position == hit.position
                )
                if unexpected_clear:
                    self.turn_event("unexpected_clear")
                elif previous:
                    self.turn_event("dialogue_changed")
            self.confirmed = ConfirmedCaption(result, anchor)
            self.display = result
            self.old_present = True
            self.caption_erased = False
            self.different_since = None
            self.cleared_at = None
            shape = speaker_shape(anchor)
            if trusted and hit.line.speaker_id and shape is not None:
                self.speakers[hit.line.speaker_id] = shape
            following = self.tracker.eligible()
            self.body_width = (
                expected_body_width(anchor, hit.line.zh, following.line.zh) if following else None
            )
            self.changed_at = self.detected_at = None
            trace.debug(
                "ocr_accept %s confirmed_frame=%d text_id=%s",
                result.ticket.trace_id,
                snap.sequence,
                hit.line.id,
            )
        else:
            if hit and hit.choice_visible:
                self.confirmed = self.display = None
                self.cleared_at = None
                self.visual.anchor(None)
            if not self.old_present and not (
                self.tracker.context
                and (self.tracker.context.options or self.tracker.context.branches)
            ):
                self.invalidate_position(keep_scene=True)
            if not (hit and hit.choice_visible):
                self.record_discard(result.timing, discard_reason(result))
            if (hit and hit.retry) or (not hit and result.reading.confidence < 0.85):
                self.gate.retry(now)
        self.update(hit.reason if hit else "已识别", result)

    def record_discard(self, timing, reason, *, validating=False):
        if self.latency:
            self.latency.ocr_discard(reason, validating=validating)
            if self.latency.detailed:
                self.latency.event("discard", ticket=self.ticket, reason=reason)
        if timing is not None and self.latency is not None:
            self.latency.record(
                "discard", timing, perf_counter(), f"{self.ticket.trace_id} {reason}"
            )


class Listener(Thread):
    def __init__(self, worker, resolve=None, latency=None, *, notify=None, predict=False):
        super().__init__(name="dialogue")
        self.worker = worker
        self.resolve = resolve
        self.latency = latency
        self.notify = notify
        self.predict = predict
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
                pool,
                self.resolve,
                self.latency,
                wakeup.set,
                predict=self.predict,
                burst=self.worker.visual_burst,
            )
            warming = pool.submit(self.warm_model)
            warming.add_done_callback(lambda _: wakeup.set())
            last_notice = None
            while not self.stop_event.is_set():
                wakeup.clear()
                snap = self.worker.latest
                state = flow.step(snap, perf_counter(), can_submit=warming.done())
                if self.worker.latest is snap:
                    state = replace(state, observed_at=snap.timestamp)
                elif state.result or self.worker.latest.session != state.session:
                    state = self.latest
                published_at = (
                    self.latest.published_at
                    if state.display is self.latest.display
                    else perf_counter()
                )
                self.latest = replace(state, published_at=published_at)
                if self.notify is not None:
                    published = self.latest
                    notice = (
                        published.session,
                        published.stream,
                        published.generation,
                        published.result,
                        published.display,
                    )
                    if last_notice != notice:
                        last_notice = notice
                        self.notify()
                timeout = max(0, flow.pending.deadline - perf_counter()) if flow.pending else 0.25
                wakeup.wait(min(0.25, timeout))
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
