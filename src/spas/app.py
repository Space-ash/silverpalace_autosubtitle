"""Manual listening and diagnostics. Screen pixels only exist in memory."""

import logging
import os
import sqlite3
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from logging.handlers import RotatingFileHandler
from pathlib import Path
from time import perf_counter

import pywintypes
import win32gui
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from .capture import BACKENDS
from .controls import GENDERS, Calibration, Hotkeys
from .database import DB_VERSION, Library, build, default_path
from .game import foreground, list_windows
from .latency import Latency
from .matcher import lookup
from .ocr import recognize, sample_image
from .overlay import Overlay, test_sentence
from .pipeline import Listener
from .resolver import Resolver
from .worker import Session, Worker

trace = logging.getLogger("spas.subtitle.ui")

STYLE = """
QWidget { background:#10171f; color:#e2e9ef; font: 14px 'Microsoft YaHei UI'; }
QLabel#title { font-size:23px; font-weight:600; }
QLabel#hint { color:#a0b3c7; }
QLabel#gold { color:#efcd8e; font-weight:600; }
QComboBox, QPushButton, QSpinBox, QLineEdit { background:#1e2b39; border:1px solid #374757;
    padding:8px 12px; border-radius:5px; }
QComboBox:hover, QPushButton:hover { background:#2b3b4e; }
QPushButton#start { background:#edcb8e; color:#172332; font-weight:600; }
QPushButton:disabled, QComboBox:disabled {color:#748090; }
QLabel#image { background:#0b1119; border-radius:5px; color:#8798aa; }
QTabBar::tab {padding:8px 16px; color:#acbccf;}
QTabBar::tab:selected {background:#1e2b39; color:#efcd8e;}
QTabWidget::pane, QTextBrowser {border:1px solid #374757;}
QTextBrowser {padding:8px;background:#0b1119;}
"""


def label(text, style=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.PlainText)
    widget.setObjectName(style)
    widget.setWordWrap(True)
    return widget


def row(layout, *items):
    line = QHBoxLayout()
    for widget in items:
        line.addWidget(widget, 1 if isinstance(widget, QComboBox) else 0)
    layout.addLayout(line)


class Panel(QWidget):
    subtitle_ready = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowTitle("SilverPalace AutoSubtitle · 0.1.0 · Phase 1E.6")
        self.setMinimumWidth(610)
        self.resize(720, 730)
        self.setStyleSheet(STYLE)
        self.overlay = Overlay()
        self.worker = Worker()
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.job = None
        self.running = False
        self.target = None
        self.generation = 0
        self.preview_time = 0
        self.last_stats = ""
        self.listener = None
        self.latency = Latency()
        self.last_measured_ticket = None
        self.latency_refresh_at = 0
        self.hotkeys = Hotkeys(self.handle_hotkey)
        self.paused = self.hidden_text = False
        self.import_job = self.cleanup = None
        self.last_ticket = None
        self.rendered_ticket = None
        self.visible_prediction = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 24)
        layout.setSpacing(12)
        layout.addWidget(label("SILVER PALACE    /    0.1", "gold"))
        layout.addWidget(label("英语剧情字幕", "title"))
        layout.addWidget(
            label("先选游戏主窗口，排除启动器。开始后切回目标窗口，切出即暂停。", "hint")
        )
        self.windows = QComboBox()
        self.windows.setMinimumContentsLength(26)
        self.windows.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.refresh = QPushButton("刷新窗口")
        self.refresh.clicked.connect(self.populate)
        row(layout, self.windows, self.refresh)
        self.mode = QComboBox()
        self.mode.addItems(["仅测试字幕", "仅采集", "采集 + 测试字幕", "连续英文字幕"])
        self.backend = QComboBox()
        self.backend.addItems(BACKENDS)
        self.backend.setEnabled(False)
        self.predict = QCheckBox("单线剧情预测")
        self.predict.setChecked(True)
        self.predict.setToolTip(
            "画面确认换句后显示单线对白，并在后台以 OCR 校验。关闭后仍使用画面提前 OCR。"
        )
        self.mode.currentIndexChanged.connect(self.mode_changed)
        self.start = QPushButton("开始测试")
        self.mode.setCurrentIndex(3)
        self.start.setObjectName("start")
        self.start.clicked.connect(self.toggle)
        row(layout, self.mode, self.backend, self.start)
        layout.addWidget(self.predict)
        self.state = label("尚未开始", "gold")
        layout.addWidget(self.state)
        self.stats = label(
            "F8 或 Ctrl+Shift+P 暂停或恢复    ·    F10 隐藏或显示    ·    Ctrl+F8 重新识别",
            "hint",
        )
        layout.addWidget(self.stats)
        self.preview = label("中文区域预览  ·  仅在目标前台时更新", "image")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setFixedHeight(84)
        layout.addWidget(self.preview)
        self.import_button = QPushButton("导入 Wiki JSON…")
        self.import_button.clicked.connect(self.choose_import)
        self.database = label("", "hint")
        row(layout, self.database, self.import_button)
        self.database.setMinimumWidth(310)
        self.database.setText(self.database_status())
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        self.debug = QTextBrowser()
        self.debug.setPlainText(
            "启动后显示最近一次 OCR 原文、匹配依据和完整英文。切出时清空画面，保留本次文字供查看。"
        )
        self.tabs.addTab(self.debug, "最近识别")
        self.latency_view = QTextBrowser()
        self.latency_view.setPlainText(self.latency.report())
        self.tabs.addTab(self.latency_view, "字幕延迟")
        self.tabs.currentChanged.connect(self.refresh_latency)
        self.calibration = Calibration()
        self.tabs.addTab(self.calibration, "区域与角色")
        offline = QWidget()
        self.tabs.addTab(offline, "单图测试")
        layout = QVBoxLayout(offline)
        layout.addWidget(label("离线单图识别   /   仅含虚构样本", "gold"))
        self.sample = QPushButton("识别自制样图")
        self.sample.clicked.connect(lambda: self.submit(None))
        self.file = QPushButton("选择中文裁图…")
        self.file.clicked.connect(self.choose)
        row(layout, self.sample, self.file)
        self.result = label("未运行。识别结果仅在此处显示，不写入日志。", "hint")
        self.result.setMinimumHeight(62)
        layout.addWidget(self.result)
        self.populate()
        self.worker.start()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(40)
        self.subtitle_ready.connect(self.refresh_subtitle, Qt.QueuedConnection)

    def mode_changed(self, index):
        self.backend.setEnabled(index != 0)
        self.start.setText("开始监听" if index == 3 else "开始测试")
        self.predict.setEnabled(index == 3)

    def database_status(self):
        if not default_path().exists():
            return "尚未导入，仍可运行 OCR 和诊断"
        try:
            with closing(Library(default_path())) as library:
                info = library.info()
                graph = (
                    "剧情图已就绪"
                    if library.version == DB_VERSION
                    else "重新导入 Wiki JSON 可启用剧情预测"
                )
                return f"{info['texts']} 条   ·   {info['tasks']} 个任务   ·   {graph}"
        except (KeyError, sqlite3.Error):
            return "数据库异常，请重新导入"

    def choose_import(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择 commissions_dialogues.json", "", "Wiki JSON (*.json)"
        )
        if path:
            self.import_button.setEnabled(False)
            self.start.setEnabled(False)
            self.database.setText("正在验证结构并构建临时库…")
            self.import_job = self.pool.submit(build, Path(path))

    def check_jobs(self):
        if self.cleanup and self.cleanup.done():
            self.cleanup = None
            self.start.setEnabled(True)
            self.import_button.setEnabled(True)
        if self.import_job and self.import_job.done():
            error = self.import_job.exception()
            if error:
                self.database.setText("导入失败，原库未变 · " + type(error).__name__)
                self.debug.setPlainText(str(error)[:240])
                self.tabs.setCurrentIndex(0)
            else:
                self.database.setText(self.database_status())
                self.debug.setPlainText("已验证并切换至新库。请开始监听。")
            self.import_job = None
            self.start.setEnabled(self.job is None)
            self.import_button.setEnabled(True)

    def handle_hotkey(self, key):
        if (
            not self.running
            or self.mode.currentIndex() != 3
            or not foreground(self.windows.currentData())
        ):
            return
        if key in (1, 4):
            self.paused = not self.paused
        elif key == 2:
            self.hidden_text = not self.hidden_text
        elif key == 3 and not self.paused:
            self.target = None
        self.tick()

    def populate(self):
        old = self.windows.currentData()
        self.windows.clear()
        self.windows.addItem("选择要测试的窗口…", None)
        for title, identity in list_windows():
            self.windows.addItem(title, identity)
            if identity == old:
                self.windows.setCurrentIndex(self.windows.count() - 1)

    def toggle(self):
        if not self.running and not self.windows.currentData():
            self.state.setText("请先选择窗口")
            return
        self.running = not self.running
        for control in (
            self.windows,
            self.mode,
            self.refresh,
            self.calibration,
            self.import_button,
            self.sample,
            self.file,
        ):
            control.setEnabled(not self.running)
        self.backend.setEnabled(not self.running and self.mode.currentIndex() != 0)
        self.paused = self.hidden_text = False
        live = self.mode.currentIndex() == 3
        self.predict.setEnabled(not self.running and live)
        self.start.setText(
            ("停止监听" if self.running else "开始监听")
            if live
            else ("停止测试" if self.running else "开始测试")
        )
        if self.running:
            self.last_stats = ""
            self.stats.setText("等待测试结果")
            if live:
                self.calibration.save_player()
                self.latency = Latency()
                self.last_measured_ticket = None
                self.debug.setPlainText("等待中文对白…")
                self.tabs.setCurrentIndex(0)
                gender = GENDERS[self.calibration.gender.currentIndex()]
                self.listener = Listener(
                    self.worker,
                    Resolver(player=self.calibration.player.text().strip(), gender=gender),
                    self.latency,
                    notify=self.subtitle_ready.emit,
                    predict=self.predict.isChecked(),
                )
                self.listener.start()
        elif self.listener:
            self.worker.select(None)
            self.listener.stop_event.set()
            self.worker.frame_ready.set()
            self.cleanup = self.pool.submit(self.listener.join)
            self.listener = None
            self.start.setEnabled(False)
            self.import_button.setEnabled(False)
        self.tick()

    def dialogue(self, snap, state, info):
        if (
            not snap.session
            or state.session != snap.session
            or snap.image is None
            or state.stream != snap.stream
        ):
            return ""
        info.append(state.status)
        story = state.story
        if story.confirmed:
            current = story.confirmed.position
            info.append(
                f"任务 {current.task} · 场景 {current.scene}"
                f" · 已确认 {current.path}（节点 {story.confirmed.node or '—'}）"
            )
            info.append(
                f"预测 {story.predicted.position.path if story.predicted else '—'}"
                f" · 后继 {story.next_kind or '—'}"
            )
        else:
            info.append("剧情位置待确认")
            if story.scene:
                info.append(f"缓存任务 {story.scene[0]} · 场景 {story.scene[1]}")
        display = state.display
        if display and (
            display.ticket.session != state.session or display.ticket.stream != state.stream
        ):
            return ""
        english = display.match.line.en if display else ""
        if (
            display
            and self.rendered_ticket != display.display_ticket
            and state.observed_at < snap.timestamp
        ):
            trace.debug("ui_defer %s latest_frame=%d", display.ticket.trace_id, snap.sequence)
            return None
        result = state.result or display
        if result and self.last_ticket != (result.ticket, result.source):
            reading, hit = result.reading, result.match
            line = hit.line if hit else None
            self.last_ticket = (result.ticket, result.source)
            source = {
                "prediction": "预测待验证",
                "verified": "预测已确认",
                "correction": "OCR 纠正",
                "restored": "OCR 确认仍为原句",
            }
            info_source = source.get(result.source, "OCR")
            self.debug.setPlainText(
                f"{info_source}    {reading.speaker}    "
                f"{reading.text if result.source != 'prediction' else line.zh}\n"
                f"{state.status}    {hit.score if hit else 0:.1f} / 100    ID  {line.id if line else '—'}\n"
                f"OCR {reading.confidence:.3f}    识别 {result.ocr_ms:.0f} ms    "
                f"匹配 {result.match_ms:.1f} ms    丢弃 {state.discarded} 次\n\n"
                f"{english or '未显示英文'}"
            )
        return english

    def hide_subtitle(self, reason):
        self.rendered_ticket = None
        self.overlay.hide(reason)
        now = perf_counter()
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

    def refresh_latency(self):
        if self.tabs.currentWidget() is self.latency_view:
            self.latency_refresh_at = perf_counter()
            scroll = self.latency_view.verticalScrollBar().value()
            self.latency_view.setPlainText(self.latency.report())
            self.latency_view.verticalScrollBar().setValue(scroll)

    def refresh_subtitle(self):
        if self.running and self.listener is not None:
            self.tick()

    def record_display(self, result, received_at, published_at):
        frame = self.overlay.presentation
        if (
            frame is None
            or result.timing is None
            or result.display_ticket == self.last_measured_ticket
        ):
            return
        self.last_measured_ticket = result.display_ticket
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

    def tick(self):
        self.check_ocr()
        self.check_jobs()
        if perf_counter() - self.latency_refresh_at > 0.5:
            self.refresh_latency()
        identity = self.windows.currentData()
        target = foreground(identity) if self.running else None
        mode = self.mode.currentIndex()
        self.hotkeys.attach(bool(target and mode == 3))
        self.start.setToolTip(
            "快捷键冲突 " + "、".join(self.hotkeys.errors) if self.hotkeys.errors else ""
        )
        if self.paused:
            target = None
        if target != self.target:
            reason = "target_change"
            if not target:
                reason = (
                    "stopped" if not self.running else "paused" if self.paused else "focus_lost"
                )
            self.hide_subtitle(reason)
            self.target = target
            self.generation += 1
            self.since = perf_counter()
            capture_target = target
            if target and mode:
                roi = self.calibration.crop(target.client)
                if mode != 1 and roi.y + roi.h > target.client.english.y:
                    self.worker.select(None)
                    self.state.setText("中文区域与英文重叠，请停止后调整")
                    self.target = None
                    return
                capture_target = replace(target, roi=roi)
            self.worker.select(
                Session(
                    capture_target,
                    self.backend.currentIndex(),
                    self.generation,
                )
                if target and mode
                else None
            )
            self.preview.setText("无活动画面")
        if not target:
            if not self.running:
                status = "已停止"
            elif self.paused:
                status = "已手动暂停 · F8 或 Ctrl+Shift+P 恢复"
            elif not win32gui.IsWindow(identity[0]):
                status = "目标窗口已关闭，请停止后刷新并重新选择"
            else:
                status = "已暂停  ·  请将目标窗口切到前台"
            self.state.setText(status)
            if self.last_stats:
                self.stats.setText("上次记录  ·  " + self.last_stats)
            return

        now = perf_counter()
        self.state.setText(
            f"前台  ·  {target.client.w} × {target.client.h}  ·  "
            f"{target.dpi / 96:.0%}  ·  {target.device}"
        )
        info = []
        state = self.listener.latest if mode == 3 else None
        received_at = perf_counter()
        snap = self.worker.latest
        try:
            if state is not None:
                text = self.dialogue(snap, state, info)
                if self.hidden_text:
                    self.hide_subtitle("manual_hide")
                    info.append("已隐藏 · F10 显示")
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
                        info.append("字幕样式异常")
                if self.hotkeys.errors:
                    info.append("热键冲突 " + "、".join(self.hotkeys.errors))
            elif mode != 1:
                ok = self.overlay.display(target, test_sentence(int(now - self.since)))
                info.append("字幕样式正常，可见性需目视" if ok else "字幕样式异常")
        except (RuntimeError, pywintypes.error, OSError) as exc:
            self.hide_subtitle("display_error")
            trace.debug("display_error %s", type(exc).__name__)
            info.append("字幕窗失败 · " + type(exc).__name__)
        if mode and snap.session and snap.session.generation == self.generation:
            cadence = (
                f"  ·  帧间隔 {snap.interval_ms:.0f} ms" if snap.interval_ms is not None else ""
            )
            boost = "  ·  画面采样加密" if snap.boosted else ""
            info.append(
                f"{snap.status}  ·  {snap.sequence} 帧 / {snap.changed} 次变化  ·  "
                f"读取 {snap.read_ms:.2f} ms{cadence}{boost}"
            )
            if snap.image is None:
                self.preview.setText("等待新帧")
            elif now - self.preview_time > 0.4:
                self.preview_time = now
                frame = snap.image
                h, w, _ = frame.shape
                image = QImage(frame.data, w, h, frame.strides[0], QImage.Format_BGR888).copy()
                self.preview.setPixmap(
                    QPixmap.fromImage(image).scaled(
                        self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation
                    )
                )
        summary = "  /  ".join(info)
        self.stats.setText(summary)
        if snap.status != "窗口变化，等待恢复":
            self.last_stats = f"{self.state.text()}  ·  {summary}"

    def choose(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择只含中文对白的图片", "", "图片 (*.png *.jpg *.jpeg *.bmp)"
        )
        if path:
            self.submit(Path(path))

    def submit(self, path):
        self.start.setEnabled(False)
        self.sample.setEnabled(False)
        self.file.setEnabled(False)
        self.result.setText("正在本地识别…")
        self.job = self.pool.submit(lambda: recognize(path if path else sample_image()))

    def check_ocr(self):
        if self.job and self.job.done():
            try:
                text, score = self.job.result()
                line, reason = lookup(text, score)
                match = f"{line.id}  ·  {line.en}" if line else reason
                self.result.setText(f"{text[:100]}  ·  OCR {score:.3f}\n{match}")
            except Exception as exc:  # noqa: BLE001 - isolate the model and image decoder
                self.result.setText("单图识别失败  ·  " + type(exc).__name__)
            self.job = None
            self.start.setEnabled(not self.import_job and not self.cleanup)
            self.sample.setEnabled(True)
            self.file.setEnabled(True)

    def closeEvent(self, event):
        self.timer.stop()
        self.hotkeys.close()
        self.retire_prediction(perf_counter())
        self.overlay.close()
        self.worker.select(None)
        if self.listener:
            self.listener.shutdown()
        self.worker.shutdown()
        self.pool.shutdown(wait=True)
        event.accept()


def main():
    root = Path(os.environ["LOCALAPPDATA"]) / "SilverPalaceAutoSubtitle"
    root.mkdir(exist_ok=True)
    logging.basicConfig(filename=root / "spas.log", encoding="utf-8", level=logging.WARNING)
    if os.environ.get("SPAS_SUBTITLE_TRACE") == "1":
        logger = logging.getLogger("spas.subtitle")
        logger.setLevel(logging.DEBUG)
        logger.propagate = False
        handler = RotatingFileHandler(
            root / "subtitle-trace.log", maxBytes=2 * 1024 * 1024, backupCount=2, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(name)s %(message)s"))
        logger.addHandler(handler)
    app = QApplication(sys.argv)
    panel = Panel()
    panel.show()
    sys.exit(app.exec())
