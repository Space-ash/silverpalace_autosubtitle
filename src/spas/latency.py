"""Monotonic timestamps in seconds, with bounded in-memory latency samples."""

import logging
from collections import defaultdict, deque
from dataclasses import dataclass
from math import ceil
from statistics import median
from threading import Lock
from typing import Literal

trace = logging.getLogger("spas.subtitle.latency")
CATEGORIES = (
    ("shown", "全部上屏"),
    ("cold", "冷启动识别"),
    ("normal", "常规识别"),
    ("retry", "重试上屏"),
    ("discard", "丢弃"),
    ("speculative", "按键提前 OCR 上屏"),
    ("visual", "画面提前 OCR 上屏"),
    ("candidate", "剧情候选快速命中"),
    ("warmup", "后台预热"),
)
EarlySource = Literal["input", "visual"]


@dataclass(frozen=True)
class Timing:
    changed_at: float
    detected_at: float
    candidate_at: float
    submitted_at: float
    input_at: float | None = None
    read_ms: float = 0
    attempt: int = 1
    early_source: EarlySource | None = None
    started_at: float | None = None
    recognized_at: float | None = None
    finished_at: float | None = None
    confirmed_at: float | None = None
    received_at: float | None = None
    painted_at: float | None = None
    presented_at: float | None = None
    ocr_ms: float = 0
    match_ms: float = 0
    cold: bool = False
    outline_at: float | None = None

    @property
    def speculative(self):
        return self.early_source is not None

    def stages(self, end):
        outcome = "上屏" if self.presented_at is not None else "丢弃"
        stages = {f"变化至{outcome}": (end - self.changed_at) * 1000, "读取": self.read_ms}
        for name, start, finish in (
            (f"按键至{outcome}", self.input_at, end),
            ("采样至检测", self.changed_at, self.detected_at),
            ("变化至候选", self.changed_at, self.candidate_at),
            ("首次变化至末次变化", self.changed_at, self.outline_at),
            ("末次变化至候选", self.outline_at, self.candidate_at),
            ("候选至提交", self.candidate_at, self.submitted_at),
            ("OCR 排队", self.submitted_at, self.started_at),
            ("候选至确认", self.candidate_at, self.confirmed_at),
            (
                "确认/OCR 至 UI",
                max(self.confirmed_at or 0, self.finished_at or 0),
                self.received_at,
            ),
            ("UI 至绘制完成", self.received_at, self.painted_at),
            ("绘制至提交完成", self.painted_at, self.presented_at),
        ):
            if start is not None and finish is not None and finish >= start:
                stages[name] = (finish - start) * 1000
        if self.finished_at is not None:
            stages.update(OCR=self.ocr_ms, 匹配=self.match_ms)
        return stages


def percentiles(values):
    ordered = sorted(values)
    return median(ordered), ordered[ceil(len(ordered) * 0.95) - 1]


class Latency:
    def __init__(self):
        self.lock = Lock()
        self.samples = defaultdict(lambda: deque(maxlen=256))
        self.last = None
        self.advances = 0
        self.early_submissions = defaultdict(int)

    def advance(self):
        with self.lock:
            self.advances += 1

    def submitted_early(self, source: EarlySource):
        with self.lock:
            self.early_submissions[source] += 1

    def record(self, kind, timing, end, key):
        stages = timing.stages(end)
        trace.debug("latency %s kind=%s timing=%r stages_ms=%r", key, kind, timing, stages)
        with self.lock:
            self.samples[kind].append(stages)
            if timing.presented_at is not None:
                self.last = stages
                self.samples["shown"].append(stages)

    def warmup(self, milliseconds):
        trace.debug("warmup ms=%.1f", milliseconds)
        with self.lock:
            self.samples["warmup"].append({"模型预热": milliseconds})

    def report(self, input_samples=0):
        with self.lock:
            samples = {kind: tuple(values) for kind, values in self.samples.items()}
            last = self.last
            advances = self.advances
            keys = self.early_submissions["input"]
            visual = self.early_submissions["visual"]
        lines = [
            (
                f"推进输入 {advances} 次  ·  提前 OCR 提交 {keys + visual} 次"
                f"（按键 {keys} / 画面 {visual}）"
            ),
            f"输入采样 {input_samples} 次",
            "",
            "最近一次上屏",
        ]
        if last:
            lines.append("  ·  ".join(f"{name} {ms:.0f} ms" for name, ms in last.items()))
        else:
            lines.append("等待字幕上屏")
        lines += [
            "",
            "P50 / P95（毫秒，括号为样本数）",
            "上屏时间以 Win32 提交完成计。变化起点为首个检出的非空文字变化帧。",
        ]
        for kind, title in CATEGORIES:
            records = samples.get(kind, ())
            lines.append(f"\n{title}  ·  {len(records)} 条")
            values = defaultdict(list)
            for record in records:
                for name, ms in record.items():
                    values[name].append(ms)
            for name, durations in values.items():
                p50, p95 = percentiles(durations)
                lines.append(f"  {name}  {p50:.0f} / {p95:.0f}  ({len(durations)})")
        return "\n".join(lines)
