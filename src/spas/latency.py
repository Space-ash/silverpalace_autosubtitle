"""Monotonic timestamps in seconds, with bounded in-memory latency samples."""

import logging
from collections import OrderedDict, defaultdict, deque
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
    ("visual", "画面提前 OCR 上屏"),
    ("candidate", "剧情候选快速命中"),
    ("prediction", "预测首次上屏"),
    ("confirmation", "预测最终确认"),
    ("correction", "纠正上屏"),
    ("ocr_first", "OCR 首次上屏"),
    ("wrong_visible", "错误预测可见时长"),
    ("warmup", "后台预热"),
)
EarlySource = Literal["visual"]


@dataclass(frozen=True)
class Timing:
    changed_at: float
    detected_at: float
    candidate_at: float
    submitted_at: float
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
        self.early_submissions = defaultdict(int)
        self.predictions = defaultdict(int)
        self.outcomes = OrderedDict()
        self.removed = OrderedDict()

    def prediction_eligible(self):
        with self.lock:
            self.predictions["eligible"] += 1

    def prediction_started(self):
        with self.lock:
            self.predictions["attempted"] += 1

    def prediction_finished(self, ticket, outcome, now):
        with self.lock:
            self.predictions[outcome] += 1
            if outcome != "unverified":
                self.samples["confirmation"].append(
                    {"变化至确认": (now - ticket.timing.changed_at) * 1000}
                )
            duration = self.removed.pop(ticket, None)
            if duration is None:
                self.remember(self.outcomes, ticket, outcome)
            elif outcome == "corrected":
                self.samples["wrong_visible"].append({"可见时长": duration})

    def prediction_removed(self, ticket, shown_at, removed_at):
        duration = max(0, removed_at - shown_at) * 1000
        with self.lock:
            outcome = self.outcomes.get(ticket)
            if outcome is None:
                self.remember(self.removed, ticket, self.removed.get(ticket, 0) + duration)
            elif outcome == "corrected":
                self.samples["wrong_visible"].append({"可见时长": duration})

    @staticmethod
    def remember(items, key, value):
        items[key] = value
        if len(items) > 256:
            items.popitem(last=False)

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
                if kind not in ("prediction", "correction"):
                    self.samples["ocr_first"].append(stages)

    def warmup(self, milliseconds):
        trace.debug("warmup ms=%.1f", milliseconds)
        with self.lock:
            self.samples["warmup"].append({"模型预热": milliseconds})

    def report(self):
        with self.lock:
            samples = {kind: tuple(values) for kind, values in self.samples.items()}
            last = self.last
            visual = self.early_submissions["visual"]
            counts = self.predictions.copy()
        eligible, attempted = counts["eligible"], counts["attempted"]
        coverage = f"{attempted / eligible:.1%}" if eligible else "—"
        lines = [
            f"画面提前 OCR 提交 {visual} 次",
            f"允许预测 {eligible} 次  ·  实际预测 {attempted} 次  ·  覆盖率 {coverage}",
            (
                f"正确 {counts['correct']} 次  ·  错误及纠正 {counts['corrected']} 次"
                f"  ·  未验证 {counts['unverified']} 次"
            ),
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
            "上屏以 Win32 提交完成计。预测和最终确认按同一轮廓变化起点分别统计。",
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
