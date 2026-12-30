"""Phase 0 diagnostics. Screen pixels only exist in memory."""

import logging
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from time import perf_counter

import pywintypes
import win32gui
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .capture import BACKENDS
from .game import foreground, list_windows
from .matcher import lookup
from .ocr import recognize, sample_image
from .overlay import Overlay, test_sentence
from .worker import Session, Worker

STYLE = """
QWidget { background:#10171f; color:#e2e9ef; font: 14px 'Microsoft YaHei UI'; }
QLabel#title { font-size:23px; font-weight:600; }
QLabel#hint { color:#a0b3c7; }
QLabel#gold { color:#efcd8e; font-weight:600; }
QComboBox, QPushButton { background:#1e2b39; border:1px solid #374757;
    padding:8px 12px; border-radius:5px; }
QComboBox:hover, QPushButton:hover { background:#2b3b4e; }
QPushButton#start { background:#edcb8e; color:#172332; font-weight:600; }
QPushButton:disabled, QComboBox:disabled {color:#748090; }
QLabel#image { background:#0b1119; border-radius:5px; color:#8798aa; }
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
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SilverPalace AutoSubtitle · 0.0.1")
        self.setMinimumWidth(590)
        self.resize(670, 610)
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
        layout = QVBoxLayout(self)
        layout.setContentsMargins(26, 22, 26, 24)
        layout.setSpacing(12)
        layout.addWidget(label("SILVER PALACE    /    PHASE 0", "gold"))
        layout.addWidget(label("全屏字幕诊断", "title"))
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
        self.mode.addItems(["01   仅测试字幕", "02   仅采集", "03   采集 + 测试字幕"])
        self.backend = QComboBox()
        self.backend.addItems(BACKENDS)
        self.backend.setEnabled(False)
        self.mode.currentIndexChanged.connect(lambda i: self.backend.setEnabled(i != 0))
        self.start = QPushButton("开始测试")
        self.start.setObjectName("start")
        self.start.clicked.connect(self.toggle)
        row(layout, self.mode, self.backend, self.start)
        self.state = label("尚未开始", "gold")
        layout.addWidget(self.state)
        self.stats = label("先检查底部英文与计数器是否在屏幕上可见。", "hint")
        layout.addWidget(self.stats)
        self.preview = label("中文区域预览  ·  仅在目标前台时更新", "image")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setFixedHeight(84)
        layout.addWidget(self.preview)
        layout.addWidget(
            label(
                "采集正常但看不到字幕时，可手动切换无边框后复测。显示器采集会包含遮挡物。", "hint"
            )
        )
        layout.addSpacing(8)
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
        self.timer.start(60)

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
        for control in (self.windows, self.mode, self.refresh):
            control.setEnabled(not self.running)
        self.backend.setEnabled(not self.running and self.mode.currentIndex() != 0)
        self.start.setText("停止测试" if self.running else "开始测试")
        if self.running:
            self.last_stats = ""
            self.stats.setText("等待测试结果")
        self.tick()

    def tick(self):
        self.check_ocr()
        identity = self.windows.currentData()
        target = foreground(identity) if self.running else None
        mode = self.mode.currentIndex()
        if target != self.target:
            self.overlay.hide()
            self.target = target
            self.generation += 1
            self.since = perf_counter()
            self.worker.select(
                Session(target, self.backend.currentIndex(), self.generation)
                if target and mode
                else None
            )
            self.preview.setText("无活动画面")
        if not target:
            if not self.running:
                status = "测试已停止"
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
        if mode != 1:
            try:
                ok = self.overlay.display(target, test_sentence(int(now - self.since)))
                info.append("字幕样式正常，可见性需目视" if ok else "字幕样式异常")
            except (RuntimeError, pywintypes.error, OSError) as exc:
                self.overlay.hide()
                info.append("字幕窗失败 · " + type(exc).__name__)
        snap = self.worker.latest
        if mode and snap.session and snap.session.generation == self.generation:
            info.append(
                f"{snap.status}  ·  {snap.sequence} 帧 / {snap.changed} 次变化  ·  "
                f"读取 {snap.read_ms:.2f} ms"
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
            self.sample.setEnabled(True)
            self.file.setEnabled(True)

    def closeEvent(self, event):
        self.timer.stop()
        self.overlay.close()
        self.worker.shutdown()
        self.pool.shutdown(wait=True, cancel_futures=True)
        event.accept()


def main():
    root = Path(os.environ["LOCALAPPDATA"]) / "SilverPalaceAutoSubtitle"
    root.mkdir(exist_ok=True)
    logging.basicConfig(filename=root / "spas.log", encoding="utf-8", level=logging.WARNING)
    app = QApplication(sys.argv)
    panel = Panel()
    panel.show()
    sys.exit(app.exec())
