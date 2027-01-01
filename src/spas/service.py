"""Manual listening, foreground sessions and offline diagnostic jobs."""

import logging
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass, replace
from enum import IntEnum
from time import perf_counter

import pywintypes
from PySide6.QtCore import QObject, Qt, QTimer, Signal

from .config import Preferences
from .controls import Hotkeys
from .database import DB_VERSION, Library, default_path
from .game import foreground
from .latency import Latency
from .library_update import LibraryUpdate
from .matcher import lookup
from .ocr import recognize, sample_image
from .overlay import Overlay, test_sentence
from .pipeline import Listener
from .resolver import Resolver
from .shortcuts import ACTIONS, Action
from .worker import Session, Worker

trace = logging.getLogger("spas.subtitle.ui")


class Mode(IntEnum):
    SUBTITLE_TEST = 0
    CAPTURE_TEST = 1
    COMBINED_TEST = 2
    LISTEN = 3


@dataclass
class HotkeyTest:
    identity: tuple[int, int]
    action: Action
    title: str
    deadline: float
    entered: bool = False
    count: int = 0


class Service(QObject):
    subtitle_ready = Signal()

    def __init__(self, parent=None, *, diagnostics=False, fonts=None):
        super().__init__(parent)
        self.overlay = Overlay(fonts)
        self.worker = Worker()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.hotkeys = Hotkeys(self.handle_hotkey)
        self.preferences = Preferences()
        self.diagnostics = diagnostics
        self.hotkey_errors = ()
        self.hotkey_test = None
        self.hotkey_report = ""
        self.running = self.paused = self.hidden_text = self.closed = False
        self.entered_foreground = False
        self.target = self.identity = self.listener = None
        self.job = self.cleanup = None
        self.generation = 0
        self.mode = Mode.LISTEN
        self.successful_backend = None
        self.display_issue = ""
        self.recent = None
        self.latency = Latency(detailed=diagnostics)
        self.last_measured_ticket = self.rendered_ticket = self.visible_prediction = None
        self.path = default_path()
        self.updater = LibraryUpdate(self.path)
        self.reload_library()
        self.image_result = "未运行。图片和识别结果保留在本次运行的内存中。"
        self.worker.start()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.setInterval(40)
        self.hotkey_timer = QTimer(self)
        self.hotkey_timer.setInterval(40)
        self.hotkey_timer.timeout.connect(self.tick_hotkey_test)
        self.wiki_timer = QTimer(self)
        self.wiki_timer.setInterval(60_000)
        self.wiki_timer.timeout.connect(self.updater.maybe_check)
        self.subtitle_ready.connect(self.refresh_subtitle, Qt.QueuedConnection)

    @property
    def busy(self):
        return bool(self.job or self.cleanup or self.updater.switching)

    def reload_library(self):
        self.has_library = False
        self.library_info = {}
        self.library_details = ""
        if not self.path.is_file():
            self.library_text = "尚未导入台词库"
            return
        try:
            with closing(Library(self.path)) as library:
                info = library.info()
                graph = (
                    "剧情图已就绪"
                    if library.version == DB_VERSION
                    else "重新导入 Wiki JSON 可启用剧情预测"
                )
                self.library_text = f"{info['texts']} 条 · {info['tasks']} 个任务 · {graph}"
                self.library_details = " · ".join(
                    item
                    for item in (
                        info.get("source"),
                        f"数据结构 {info['schema']}" if info.get("schema") else None,
                        f"导入日期 {info['imported'][:10]}" if info.get("imported") else None,
                    )
                    if item
                )
                self.has_library = True
                self.library_info = info
        except (KeyError, sqlite3.Error):
            self.library_text = "台词库无法读取，请重新导入"

    def configure_library(self, preferences):
        self.updater.configure(preferences)
        if preferences.online and preferences.auto_check:
            if not self.wiki_timer.isActive():
                self.wiki_timer.start()
                QTimer.singleShot(0, self, self.updater.maybe_check)
        else:
            self.wiki_timer.stop()

    def import_file(self, path):
        return self.updater.import_file(path)

    def rollback_library(self):
        if not self.running and not self.busy:
            return self.updater.rollback()
        self.updater.message = "请关闭英文字幕，等待当前操作结束后再回滚。"
        return False

    def submit_image(self, path, *, full=False):
        if not self.running and not self.busy:
            self.image_result = "正在本地识别…"
            prefs = self.preferences
            self.job = self.pool.submit(
                recognize, path if path else sample_image(), crop=prefs.crop if full else None
            )

    def poll_jobs(self):
        if self.cleanup and self.cleanup.done():
            self.cleanup.result()
            self.cleanup = None
        if self.updater.poll(idle=not (self.running or self.cleanup or self.job)):
            self.reload_library()
            self.recent = None
        if self.job and self.job.done():
            try:
                text, score = self.job.result()
                line, reason = lookup(text, score)
                match = f"{line.id} · {line.en}" if line else reason
                self.image_result = f"{text[:100]} · OCR {score:.3f}\n{match}"
            except Exception as exc:  # noqa: BLE001 - isolate the model and image decoder
                self.image_result = "单图识别失败 · " + type(exc).__name__
            self.job = None

    def begin(self, identity, mode, backend, preferences):
        if self.running or self.busy or self.closed or not identity:
            return
        self.identity, self.mode, self.backend = identity, mode, backend
        self.preferences = preferences
        self.running = True
        self.paused = self.hidden_text = False
        self.entered_foreground = False
        self.hotkey_errors = ()
        self.recent = None
        if mode == Mode.LISTEN:
            self.latency = Latency(detailed=self.diagnostics)
            self.last_measured_ticket = None
            self.listener = Listener(
                self.worker,
                Resolver(self.path, player=preferences.name, gender=preferences.gender),
                self.latency,
                notify=self.subtitle_ready.emit,
                predict=preferences.predict,
            )
            self.listener.start()
        self.timer.start()
        self.tick()

    def stop(self):
        if not self.running:
            return
        self.running = self.paused = self.hidden_text = False
        self.timer.stop()
        self.tick()
        if self.listener:
            self.listener.stop_event.set()
            self.worker.frame_ready.set()
            self.cleanup = self.pool.submit(self.listener.join)
            self.listener = None

    def pause_or_resume(self):
        if self.running and self.mode == Mode.LISTEN:
            self.paused = not self.paused
            self.tick()

    def toggle_subtitles(self):
        if self.running and self.mode == Mode.LISTEN:
            self.hidden_text = not self.hidden_text
            self.tick()

    def recognize_again(self):
        if self.running and not self.paused and self.mode == Mode.LISTEN:
            self.worker.select(None)
            self.hide_subtitle("manual_recognize")
            self.target = None
            self.tick()

    def regular_hotkeys(self, target):
        if self.hotkey_test:
            return
        enabled = bool(target and self.running and self.mode == Mode.LISTEN)
        if enabled != self.hotkeys.enabled:
            self.hotkeys.attach(enabled)
            if enabled:
                self.hotkey_errors = tuple(self.hotkeys.errors)

    def install_hotkeys(self, preferences):
        errors = self.hotkeys.configure(
            preferences.shortcuts(),
            keep_active=bool(
                self.running and self.mode == Mode.LISTEN and foreground(self.identity)
            ),
        )
        self.hotkey_errors = tuple(self.hotkeys.errors)
        return errors

    def restore_hotkeys(self, preferences):
        self.hotkeys.attach(False)
        self.hotkeys.bindings = preferences.shortcuts()
        self.hotkey_errors = ()
        self.regular_hotkeys(foreground(self.identity))

    def start_hotkey_test(self, identity, action, title):
        if self.hotkey_test or not identity or not title:
            return
        self.hotkeys.attach(False)
        self.hotkey_test = HotkeyTest(identity, action, title, perf_counter() + 12)
        self.hotkey_report = f"{title} · 请在 12 秒内切回游戏，然后按下组合键。"
        self.hotkey_timer.start()
        self.tick_hotkey_test()

    def tick_hotkey_test(self):
        test = self.hotkey_test
        if not test:
            return
        now = perf_counter()
        if now >= test.deadline:
            self.end_hotkey_test("超时")
        elif foreground(test.identity):
            if not test.entered:
                test.entered = True
                test.deadline = now + 8
                self.hotkeys.bindings = {test.action: test.title}
                try:
                    self.hotkeys.attach(True)
                except OSError as exc:
                    self.end_hotkey_test(
                        f"注册失败（Win32 {getattr(exc, 'winerror', 0) or 0}）", failed=True
                    )
                else:
                    if self.hotkeys.errors:
                        self.end_hotkey_test(str(self.hotkeys.errors[0]), failed=True)
                    else:
                        self.hotkey_report = f"{test.title} · 注册成功，等候 WM_HOTKEY（8 秒）。"
        elif test.entered:
            self.end_hotkey_test("已离开游戏前台")

    def end_hotkey_test(self, reason="测试已结束", *, failed=False):
        test = self.hotkey_test
        if test:
            self.hotkey_timer.stop()
            self.hotkey_test = None
            if test.count:
                detail = f"注册成功 · 已收到 WM_HOTKEY × {test.count} · {reason}"
            elif failed:
                detail = reason
            elif test.entered:
                detail = f"注册成功 · {reason} · 未收到 WM_HOTKEY"
            else:
                detail = f"{reason} · 未进入所选游戏前台，未注册"
            self.hotkey_report = f"{ACTIONS[test.action][1]} · {test.title} · {detail}"
            self.restore_hotkeys(self.preferences)

    def handle_hotkey(self, key):
        if test := self.hotkey_test:
            if key == test.action and test.entered and foreground(test.identity):
                test.count += 1
                self.hotkey_report = f"{test.title} · 注册成功 · 已收到 WM_HOTKEY × {test.count}"
            return
        if not self.running or self.mode != Mode.LISTEN or not foreground(self.identity):
            return
        if key == Action.PAUSE:
            self.pause_or_resume()
        elif key == Action.HIDE:
            self.toggle_subtitles()
        elif key == Action.RECOGNIZE:
            self.recognize_again()

    def dialogue(self, snap, state):
        if (
            not snap.session
            or state.session != snap.session
            or snap.image is None
            or state.stream != snap.stream
        ):
            return ""
        display = state.display
        if display and (
            display.ticket.session != state.session or display.ticket.stream != state.stream
        ):
            return ""
        if (
            display
            and self.rendered_ticket != display.display_ticket
            and state.observed_at < snap.timestamp
        ):
            trace.debug("ui_defer %s latest_frame=%d", display.ticket.trace_id, snap.sequence)
            return None
        return display.match.line.en if display else ""

    def refresh_subtitle(self):
        if self.running and self.listener is not None:
            self.tick()

    def update_layout(self, preferences):
        old, self.preferences = self.preferences, preferences
        if self.target and old.crop(self.target.client) != preferences.crop(self.target.client):
            self.worker.select(None)
            self.hide_subtitle("crop_change")
            self.target = None
        elif self.target:
            self.target = self.layout_target(self.target)
        if self.running:
            self.tick()

    def layout_target(self, target):
        client = target.client
        crop = self.preferences.crop(client)
        return replace(
            target,
            roi=crop,
            english_roi=client.safe_english(
                self.preferences.english(client), crop, adjust=True, monitor=target.monitor
            ),
            subtitle_style=self.preferences.style,
        )

    def tick(self):
        if not self.running and self.target is None:
            self.regular_hotkeys(None)
            return
        target = foreground(self.identity) if self.running else None
        self.regular_hotkeys(target)
        if target:
            self.entered_foreground = True
        if self.paused:
            target = None
        if target != self.target:
            reason = "target_change"
            if not target:
                reason = (
                    "stopped" if not self.running else "paused" if self.paused else "focus_lost"
                )
            self.hide_subtitle(reason)
            self.generation += 1
            self.since = perf_counter()
            session = None
            if target:
                target = self.layout_target(target)
                if self.mode != Mode.SUBTITLE_TEST:
                    session = Session(target, self.backend, self.generation)
            self.target = target
            self.worker.select(session)
        self.display_issue = ""
        if self.target is None:
            return
        if self.target.english_roi is None and self.mode != Mode.CAPTURE_TEST:
            self.hide_subtitle("unsafe_position")
            self.display_issue = "英文框缺少安全空间，字幕已暂时隐藏"
            return

        now = perf_counter()
        state = self.listener.latest if self.listener else None
        received_at = perf_counter()
        snap = self.worker.latest
        if (
            snap.session
            and snap.session.generation == self.generation
            and snap.image is not None
            and snap.status == "已取帧"
        ):
            self.successful_backend = snap.session.backend
        self.present(self.target, now, state, received_at, snap)

    def present(self, target, now, state, received_at, snap):
        try:
            if state is not None:
                text = self.dialogue(snap, state)
                if self.hidden_text:
                    self.hide_subtitle("manual_hide")
                elif text is not None:
                    display = state.display if text else None
                    ticket = display.display_ticket if display else None
                    context = f"session={self.generation} generation={state.generation} frame={snap.sequence}"
                    previous_ticket = self.rendered_ticket
                    previous_owner = self.overlay.ticket
                    owner = display.ticket if display else None
                    ok = self.overlay.display(target, text, ticket=owner, context=context)
                    frame = self.overlay.presentation
                    at = frame.presented_at if frame else perf_counter()
                    self.rendered_ticket = ticket if ok else None
                    if self.visible_prediction and (
                        not ok
                        or ticket != self.visible_prediction[0]
                        or display.source != "prediction"
                    ):
                        self.retire_prediction(at)
                    ownership_update = self.overlay.reused and owner != previous_owner
                    if ok and (frame or ownership_update):
                        line_id = display.match.line.id if display else None
                        self.latency.subtitle_presented(
                            text, line_id, owner, at, reused=self.overlay.reused
                        )
                    if ok and display:
                        self.record_display(display, received_at, state.published_at)
                        if frame and display.source == "prediction" and not self.visible_prediction:
                            self.visible_prediction = (ticket, at)
                            self.latency.prediction_presented(ticket)
                        elif display.source != "prediction" and (frame or ownership_update):
                            self.latency.caption_presented(
                                ticket, fresh=bool(frame and ticket != previous_ticket)
                            )
                    if not ok:
                        self.display_issue = "字幕样式异常"
                result = state.result or state.display
                if (
                    text is not None
                    and result
                    and snap.image is not None
                    and state.session == snap.session
                    and state.stream == snap.stream
                    and (self.recent is None or self.recent[0] is not result)
                ):
                    self.recent = (result, state, text)
            elif self.mode in (Mode.SUBTITLE_TEST, Mode.COMBINED_TEST):
                ok = self.overlay.display(target, test_sentence(int(now - self.since)))
                if not ok:
                    self.display_issue = "字幕样式异常"
        except (RuntimeError, pywintypes.error, OSError) as exc:
            self.hide_subtitle("display_error")
            trace.debug("display_error %s", type(exc).__name__)
            self.display_issue = "字幕窗失败 · " + type(exc).__name__

    def hide_subtitle(self, reason):
        previous = self.overlay.ticket
        self.rendered_ticket = None
        self.overlay.hide(reason)
        now = perf_counter()
        if previous and self.latency.detailed:
            self.latency.event("clear", ticket=previous, reason=reason, at=now)
        self.retire_prediction(now)
        if reason == "display_error":
            self.latency.subtitle_presented("", None, None, now)
        else:
            self.latency.reset_display_history()

    def retire_prediction(self, now):
        if self.visible_prediction:
            ticket, shown_at = self.visible_prediction
            self.visible_prediction = None
            self.latency.prediction_removed(ticket, shown_at, now)

    def record_display(self, result, received_at, published_at):
        frame = self.overlay.presentation
        if (
            not self.latency.detailed
            or frame is None
            or result.timing is None
            or result.display_ticket == self.last_measured_ticket
        ):
            return
        self.last_measured_ticket = result.display_ticket
        if frame.layout_ms is not None and frame.layout_ms >= 100:
            self.latency.event("slow_layout", ticket=result.ticket, duration=frame.layout_ms)
        timing = replace(
            result.timing,
            received_at=received_at,
            published_at=published_at,
            dispatch_at=frame.dispatch_at,
            painted_at=frame.painted_at,
            layer_started_at=frame.layer_started_at,
            layer_submitted_at=frame.layer_submitted_at,
            presented_at=frame.presented_at,
            surface_ms=frame.surface_ms,
            layout_ms=frame.layout_ms,
            font_ms=frame.font_ms,
            wrap_ms=frame.wrap_ms,
            glyph_ms=frame.glyph_ms,
            window_ms=frame.window_ms,
        )
        if result.source == "prediction":
            kind = "prediction"
        elif result.source == "correction":
            kind = "correction"
        elif result.source == "restored":
            kind = "restore"
        elif timing.cold:
            kind = "cold"
        elif timing.attempt > 1:
            kind = "retry"
        elif result.match and "分支首句" in result.match.reason:
            kind = "candidate"
        elif timing.early_source == "visual":
            kind = "visual"
        else:
            kind = "normal"
        ticket = (
            result.display_ticket
            if kind == "restore"
            else (result.prediction_ticket or result.display_ticket)
        )
        turn = (ticket.session.generation, ticket.stream, ticket.generation)
        self.latency.record(kind, timing, timing.presented_at, result.ticket.trace_id, turn=turn)

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.running = False
        self.timer.stop()
        self.hotkey_timer.stop()
        self.wiki_timer.stop()
        self.updater.cancel()
        self.hotkey_test = None
        self.hotkeys.close()
        self.retire_prediction(perf_counter())
        self.overlay.close()
        self.worker.select(None)
        if self.listener:
            self.listener.shutdown()
            self.listener = None
        self.worker.shutdown()
        self.pool.shutdown(wait=True)
        self.updater.close()
