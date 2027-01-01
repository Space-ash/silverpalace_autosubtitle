"""Bounded diagnostic events with session-local, anonymous caption numbers."""

from collections import OrderedDict, deque
from threading import Lock
from time import perf_counter

LIMIT = 512
KINDS = {
    "outline",
    "prediction_start",
    "prediction_end",
    "lock_expired",
    "clear",
    "submit",
    "reuse",
    "restore",
    "discard",
    "slow_layout",
}
REASONS = {
    "visible",
    "missing",
    "correct",
    "corrected",
    "same_as_previous",
    "unverified",
    "session",
    "stream",
    "capture",
    "text_disappeared",
    "outline_changed",
    "old_body_returned",
    "timeout",
    "manual_hide",
    "manual_recognize",
    "paused",
    "focus_lost",
    "target_change",
    "stopped",
    "crop_change",
    "unsafe_position",
    "display_error",
    "no_caption",
    "obsolete",
    "low_confidence",
    "conflict",
    "unmatched",
    "validation_retry",
    "error",
}


class Timeline:
    def __init__(self):
        self.events = deque(maxlen=LIMIT)
        self.captions = OrderedDict()
        self.caption_number = self.number = 0
        self.origin = perf_counter()
        self.lock = Lock()

    def add(
        self, kind, *, ticket=None, at=None, caption=None, reason=None, duration=None, frame=None
    ):
        if kind not in KINDS:
            return
        with self.lock:
            self.number += 1
            item = {
                "event": self.number,
                "at_ms": round(1000 * ((perf_counter() if at is None else at) - self.origin), 2),
                "kind": kind,
            }
            if getattr(ticket, "session", None) is not None:
                frame = (
                    ticket.session.generation,
                    ticket.stream,
                    ticket.generation,
                    ticket.sequence,
                )
            if frame:
                item.update(zip(("session", "stream", "generation", "frame"), frame, strict=True))
            if caption:
                if caption not in self.captions:
                    self.caption_number += 1
                    self.captions[caption] = self.caption_number
                    if len(self.captions) > LIMIT:
                        self.captions.popitem(last=False)
                self.captions.move_to_end(caption)
                item["caption"] = self.captions[caption]
            if reason in REASONS:
                item["reason"] = reason
            if duration is not None:
                item["duration_ms"] = round(duration, 2)
            self.events.append(item)

    def snapshot(self):
        with self.lock:
            return tuple(dict(item) for item in self.events)
