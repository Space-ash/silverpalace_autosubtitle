"""Single latest-frame mailbox. The UI invalidates it synchronously on state changes."""

import logging
from dataclasses import dataclass, replace
from threading import Condition, Thread
from time import perf_counter

# Import COM bindings on the main thread, where their atexit hooks run.
import comtypes
import numpy as np

from .capture import open_backend
from .game import foreground
from .geometry import Target


@dataclass(frozen=True)
class Session:
    target: Target
    backend: int
    generation: int


@dataclass(frozen=True)
class Snapshot:
    session: Session | None = None
    sequence: int = 0
    changed: int = 0
    timestamp: float = 0
    read_ms: float = 0
    status: str = "未采集"
    image: np.ndarray | None = None
    input_at: float | None = None


def diagnose(exc):
    if "887a0026" in str(exc).lower() or getattr(exc, "hresult", 0) == -2005270490:
        return "DXGI 访问丢失"
    if isinstance(exc, (ValueError, RuntimeError)):
        return str(exc)[:120]
    return type(exc).__name__


class Worker(Thread):
    def __init__(self):
        super().__init__(name="capture")
        self.cv = Condition()
        self.latest = Snapshot()
        self.done = False

    def select(self, session):
        with self.cv:
            if self.latest.session != session:
                self.latest = Snapshot(session, status="启动采集" if session else "未采集")
                self.cv.notify()

    def publish(self, snap):
        with self.cv:
            if snap.session == self.latest.session and not self.done:
                self.latest = snap

    def shutdown(self):
        with self.cv:
            self.latest = Snapshot()
            self.done = True
            self.cv.notify()
        self.join()

    def run(self):
        comtypes.CoInitialize()
        try:
            while True:
                with self.cv:
                    self.cv.wait_for(lambda: self.done or self.latest.session)
                    if self.done:
                        return
                    session = self.latest.session
                self.stream(session)
                # A focus/geometry change may be noticed before the Qt timer.
                # Drop the old image immediately and avoid spinning until the next tick.
                with self.cv:
                    if self.latest.session == session:
                        self.latest = Snapshot(session, status="窗口变化，等待恢复")
                        self.cv.wait(timeout=0.1)
        finally:
            comtypes.CoUninitialize()

    def stream(self, session):
        target = session.target
        camera = None
        delay = 0.5
        last_frame = perf_counter()
        while not self.done and self.latest.session == session:
            start = perf_counter()
            wait = 0.1
            try:
                if foreground((target.hwnd, target.pid)) != target:
                    break
                if camera is None:
                    camera = open_backend(session.backend, target)
                    last_frame = perf_counter()
                before = perf_counter()
                image = camera.read()
                now = perf_counter()
                if foreground((target.hwnd, target.pid)) != target:
                    break
                old = self.latest
                if old.session != session:
                    break
                if image is not None:
                    last_frame, delay = now, 0.5
                    changed = old.image is not None and not np.array_equal(image, old.image)
                    status = "近黑帧，需换场景复测" if image.max() < 8 else "已取帧"
                    self.publish(
                        Snapshot(
                            session,
                            old.sequence + 1,
                            old.changed + int(changed),
                            now,
                            (now - before) * 1000,
                            status,
                            image,
                        )
                    )
                elif now - last_frame > 2:
                    self.publish(replace(old, status="暂无新帧，请移动画面确认", image=None))
                    wait = 0.3
            except Exception as exc:  # noqa: BLE001 - native backend isolation boundary
                self.close(camera)
                camera = None
                wait = delay
                delay = min(5, delay * 2)
                self.publish(
                    Snapshot(session, status=f"采集失败 · {diagnose(exc)} · {wait:g}s 后重试")
                )
                wait += perf_counter() - start
            with self.cv:
                self.cv.wait_for(
                    lambda: self.done or self.latest.session != session,
                    timeout=max(0, wait - (perf_counter() - start)),
                )
        self.close(camera)

    @staticmethod
    def close(camera):
        if camera:
            try:
                camera.close()
            except Exception as exc:  # noqa: BLE001 - cleanup must not terminate the worker
                logging.getLogger(__name__).warning("capture close: %s", type(exc).__name__)
