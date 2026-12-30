from threading import Event
from time import perf_counter

from spas import pipeline
from spas.geometry import Rect, Target
from spas.latency import Latency
from spas.model import Line, Match
from spas.ocr import sample_image
from spas.pipeline import Listener, Result
from spas.reading import Reading
from spas.worker import Session, Snapshot, Worker


def test_async_warmup_preserves_latest_frame_and_notifies_after_confirmation(monkeypatch):
    warming, release, submitted, notification = Event(), Event(), Event(), Event()
    image = sample_image()
    rect = Rect(0, 0, 2560, 1440)
    session = Session(Target(1, 2, rect, rect, rect, "test", 96), 2, 1, True)
    worker = Worker()
    latency = Latency()
    worker.select(session)

    def warmup():
        warming.set()
        assert release.wait(4)

    tickets = []

    def evaluate(ticket, *_):
        tickets.append(ticket)
        submitted.set()
        return Result(
            ticket, Reading("测试", 1), Match("精确匹配", 100, Line("1", "测试", "Test.")), 1, 0
        )

    def notify():
        if listener.latest.result:
            notification.set()

    monkeypatch.setattr(pipeline, "warmup", warmup)
    monkeypatch.setattr(pipeline, "evaluate", evaluate)
    listener = Listener(worker, latency=latency, low_latency=True, notify=notify)
    listener.start()
    try:
        assert warming.wait(2)
        now = perf_counter()
        worker.publish(Snapshot(session, 1, timestamp=now - 0.3, image=image))
        # Release after the listener has seen the first frame, then publish
        # a stable frame while warmup still owns the only executor thread.
        for _ in range(50):
            if listener.latest.has_dialogue:
                break
            notification.wait(0.02)
        assert listener.latest.has_dialogue
        worker.publish(Snapshot(session, 2, timestamp=now - 0.1, image=image))
        assert not submitted.is_set()
        release.set()
        assert submitted.wait(2)
        assert tickets[0].sequence == 2 and not notification.is_set()
        worker.publish(Snapshot(session, 3, timestamp=perf_counter(), image=image))
        assert notification.wait(2)
        assert listener.latest.result.ticket == tickets[0]
        assert "后台预热  ·  1 条" in latency.report()
    finally:
        release.set()
        listener.shutdown()
