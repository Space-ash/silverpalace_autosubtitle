"""Monotonic timestamps in seconds, with bounded in-memory latency samples."""

import logging
from collections import OrderedDict, defaultdict, deque
from dataclasses import dataclass
from math import ceil
from statistics import median
from threading import Lock
from typing import Literal

from .timeline import Timeline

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
    ("restore", "原句恢复上屏"),
    ("ocr_first", "OCR 首次上屏"),
    ("wrong_visible", "错误预测可见时长"),
    ("unverified_visible", "未验证预测可见时长"),
    ("same_english_gap", "非主动清空后恢复相同英文"),
    ("warmup", "后台预热"),
)
EarlySource = Literal["visual"]
TURN_LABELS = {
    "position_confirmed": "已确认剧情位置",
    "unique_successor": "具有唯一合法对白后继",
    "no_context": "无剧情上下文",
    "position_unresolved": "有场景但位置待确认",
    "branch_blocked": "选项或分支禁止预测",
    "other_boundary": "其他不可预测后继",
    "visual_unstable": "视觉轮廓不稳定",
    "detection_noise": "背景噪声或检测失败",
    "text_disappeared": "文字消失",
    "position_lost": "剧情定位失效",
    "old_body_blocked": "旧正文仍在而阻止预测",
    "shape_conflict": "后继外形或说话人冲突",
    "caption_held": "已确认字幕锁定维持",
    "caption_cleared": "锁定到期后清空",
    "unexpected_clear": "疑似异常清空（短时恢复同一节点）",
    "repeat_display": "同一字幕票据重复上屏",
    "dialogue_changed": "OCR 确认换句",
    "handoff_started": "超时后进入短交接",
    "handoff_completed": "超时后完成平滑交接",
    "handoff_same_english": "超时后确认相同英文",
    "same_english_repainted": "相同英文跨票据重新上屏",
    "same_id_after_blank": "相同台词 ID 短时清空后恢复",
    "same_pixels_reused": "相同视觉内容跳过重复绘制",
}
CANCEL_LABELS = {
    "session": "监听会话变更",
    "stream": "捕获流变更",
    "capture": "采集不可用",
    "text_disappeared": "文字消失",
    "outline_changed": "轮廓再次切换",
    "old_body_returned": "检测到原句轮廓",
    "timeout": "OCR 验证超时",
}
DISCARD_LABELS = {
    "obsolete": "过期 obsolete",
    "low_confidence": "低置信度",
    "conflict": "候选冲突",
    "unmatched": "未命中",
    "validation_retry": "验证重试",
    "error": "OCR 异常",
}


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
    published_at: float | None = None
    dispatch_at: float | None = None
    layer_started_at: float | None = None
    layer_submitted_at: float | None = None
    surface_ms: float | None = None
    layout_ms: float | None = None
    font_ms: float | None = None
    wrap_ms: float | None = None
    glyph_ms: float | None = None
    window_ms: float | None = None

    @property
    def speculative(self):
        return self.early_source is not None

    def stages(self, end, kind=None):
        outcome = "上屏" if self.presented_at is not None else "丢弃"
        if kind == "correction":
            outcome = "纠正上屏"
        elif kind == "restore":
            outcome = "恢复上屏"
        stages = {f"变化至{outcome}": (end - self.changed_at) * 1000, "读取": self.read_ms}
        ocr_ready = None
        if self.confirmed_at is not None and self.finished_at is not None:
            ocr_ready = max(self.confirmed_at, self.finished_at)
        for name, start, finish in (
            ("采样至检测", self.changed_at, self.detected_at),
            ("变化至候选", self.changed_at, self.candidate_at),
            ("首次变化至末次变化", self.changed_at, self.outline_at),
            ("末次变化至候选", self.outline_at, self.candidate_at),
            ("候选至提交", self.candidate_at, self.submitted_at),
            ("OCR 排队", self.submitted_at, self.started_at),
            ("候选至确认", self.candidate_at, self.confirmed_at),
            ("确认/OCR 至 UI", ocr_ready, self.received_at),
            (
                "预测请求至 UI",
                self.submitted_at if kind == "prediction" else None,
                self.received_at,
            ),
            ("UI 至绘制完成", self.received_at, self.painted_at),
            ("绘制至提交完成", self.painted_at, self.presented_at),
            ("发布至 UI 取用", self.published_at, self.received_at),
            ("UI 取用至绘制调用", self.received_at, self.dispatch_at),
            ("Win32 图层提交", self.layer_started_at, self.layer_submitted_at),
            ("提交至可见", self.layer_submitted_at, self.presented_at),
        ):
            if start is not None and finish is not None and finish >= start:
                stages[name] = (finish - start) * 1000
        if self.finished_at is not None:
            stages.update(OCR=self.ocr_ms, 匹配=self.match_ms)
        for name, ms in (
            ("图层位图分配", self.surface_ms),
            ("文本布局与字形", self.layout_ms),
            ("字体选择", self.font_ms),
            ("换行测宽", self.wrap_ms),
            ("字形路径", self.glyph_ms),
            ("Win32 图层窗口创建", self.window_ms),
        ):
            if ms is not None:
                stages[name] = ms
        return stages


def percentiles(values):
    ordered = sorted(values)
    return median(ordered), ordered[ceil(len(ordered) * 0.95) - 1]


@dataclass
class Exposure:
    visible: bool = False
    rendered: bool = False
    duration: float = 0
    outcome: str | None = None
    recorded: bool = False


class Latency:
    def __init__(self, *, detailed=True):
        self.detailed = detailed
        self.timeline = Timeline() if detailed else None
        self.lock = Lock()
        self.samples = defaultdict(lambda: deque(maxlen=256))
        self.last = None
        self.early_submissions = defaultdict(int)
        self.predictions = defaultdict(int)
        self.exposures = OrderedDict()
        self.confirmed_presentations = OrderedDict()
        self.visible_outcomes = defaultdict(int)
        self.turns = defaultdict(int)
        self.cancellations = defaultdict(int)
        self.discards = defaultdict(int)
        self.displayed_turns = OrderedDict()
        self.first_shown = self.first_predicted = 0
        self.last_caption = None
        self.blank_at = None

    def reset_display_history(self):
        with self.lock:
            self.last_caption = self.blank_at = None

    def event(self, kind, **details):
        if self.timeline:
            self.timeline.add(kind, **details)

    def subtitle_presented(self, text, line_id, ticket, at, *, reused=False):
        if not self.detailed:
            return
        text = " ".join(text.split())
        with self.lock:
            if not text:
                if self.last_caption and self.blank_at is None:
                    self.blank_at = at
                    _, previous_id, previous_ticket = self.last_caption
                    self.event(
                        "clear",
                        ticket=previous_ticket,
                        caption=previous_id,
                        at=at,
                        reason="no_caption",
                    )
                return
            if self.last_caption:
                previous_text, previous_id, previous_ticket = self.last_caption
                if reused and previous_ticket != ticket:
                    self.turns["same_pixels_reused"] += 1
                if not reused and previous_text == text and previous_ticket != ticket:
                    self.turns["same_english_repainted"] += 1
                if not reused and self.blank_at is not None:
                    gap = at - self.blank_at
                    if previous_text == text and gap >= 0:
                        self.samples["same_english_gap"].append({"空白时长": gap * 1000})
                        self.event(
                            "restore", ticket=ticket, caption=line_id, at=at, duration=gap * 1000
                        )
                    if line_id and previous_id == line_id and 0 <= gap <= 1.0:
                        self.turns["same_id_after_blank"] += 1
            self.last_caption = (text, line_id, ticket)
            self.blank_at = None
            self.event("reuse" if reused else "submit", ticket=ticket, caption=line_id, at=at)

    def turn_event(self, reason):
        with self.lock:
            self.turns[reason] += 1

    def ocr_discard(self, reason, *, validating=False):
        with self.lock:
            self.discards[reason] += 1
            if validating:
                self.discards["validation_retry"] += 1

    def prediction_eligible(self):
        with self.lock:
            self.predictions["eligible"] += 1

    def prediction_started(self):
        with self.lock:
            self.predictions["attempted"] += 1

    def prediction_finished(self, ticket, outcome, now, reason=None):
        with self.lock:
            self.predictions[outcome] += 1
            if reason:
                self.cancellations[reason] += 1
            if self.detailed and outcome != "unverified":
                self.samples["confirmation"].append(
                    {"变化至 OCR 最终确认": (now - ticket.timing.changed_at) * 1000}
                )
            exposure = self.exposure(ticket)
            exposure.outcome = outcome
            self.record_exposure(exposure)

    def prediction_presented(self, ticket):
        with self.lock:
            exposure = self.exposure(ticket)
            exposure.rendered = exposure.visible = True

    def prediction_removed(self, ticket, shown_at, removed_at):
        with self.lock:
            exposure = self.exposure(ticket)
            exposure.rendered = True
            exposure.visible = False
            exposure.duration += max(0, removed_at - shown_at) * 1000
            self.record_exposure(exposure)

    def exposure(self, ticket):
        if ticket not in self.exposures:
            self.remember(self.exposures, ticket, Exposure())
        return self.exposures[ticket]

    def record_exposure(self, exposure):
        if exposure.visible or not exposure.rendered or not exposure.outcome or exposure.recorded:
            return
        exposure.recorded = True
        self.visible_outcomes[exposure.outcome] += 1
        if exposure.outcome in ("same_as_previous", "corrected"):
            self.samples["wrong_visible"].append({"可见时长": exposure.duration})
        elif exposure.outcome == "unverified":
            self.samples["unverified_visible"].append({"可见时长": exposure.duration})

    def caption_presented(self, ticket, fresh):
        with self.lock:
            if fresh and ticket in self.confirmed_presentations:
                self.turns["repeat_display"] += 1
            self.remember(self.confirmed_presentations, ticket, True)

    @staticmethod
    def remember(items, key, value):
        items[key] = value
        if len(items) > 256:
            items.popitem(last=False)

    def submitted_early(self, source: EarlySource):
        with self.lock:
            self.early_submissions[source] += 1

    def record(self, kind, timing, end, key, *, turn=None):
        if not self.detailed:
            return
        stages = timing.stages(end, kind)
        trace.debug("latency %s kind=%s timing=%r stages_ms=%r", key, kind, timing, stages)
        with self.lock:
            self.samples[kind].append(stages)
            if timing.presented_at is not None:
                self.last = stages
                self.samples["shown"].append(stages)
                if turn is None or turn not in self.displayed_turns:
                    if turn is not None:
                        self.remember(self.displayed_turns, turn, True)
                    self.first_shown += 1
                    self.first_predicted += int(kind == "prediction")
                    if kind != "prediction":
                        self.samples["ocr_first"].append(stages)

    def warmup(self, milliseconds):
        if not self.detailed:
            return
        trace.debug("warmup ms=%.1f", milliseconds)
        with self.lock:
            self.samples["warmup"].append({"模型预热": milliseconds})

    def report(self):
        with self.lock:
            samples = {kind: tuple(values) for kind, values in self.samples.items()}
            last = self.last
            visual = self.early_submissions["visual"]
            counts = self.predictions.copy()
            turns, cancels, discards = (
                self.turns.copy(),
                self.cancellations.copy(),
                self.discards.copy(),
            )
            first_shown, first_predicted = self.first_shown, self.first_predicted
            visible_outcomes = self.visible_outcomes.copy()
        eligible, attempted = counts["eligible"], counts["attempted"]
        verified = counts["correct"] + counts["corrected"] + counts["same_as_previous"]

        def ratio(numerator, denominator):
            return f"{numerator / denominator:.1%}" if denominator else "—"

        def breakdown(labels, values):
            return "  ·  ".join(f"{title} {values[key]} 次" for key, title in labels.items())

        lines = [
            f"画面提前 OCR 提交 {visual} 次",
            (
                f"允许预测 {eligible} 次  ·  实际发起 {attempted} 次"
                f"  ·  发起比例 {ratio(attempted, eligible)}"
            ),
            (
                f"预测实际首次上屏占比 {ratio(first_predicted, first_shown)}"
                f"（{first_predicted}/{first_shown}）"
            ),
            (
                f"正确 {counts['correct']} 次  ·  错误及纠正 {counts['corrected']} 次"
                f"  ·  OCR 确认仍为原句 {counts['same_as_previous']} 次"
                f"  ·  未验证 {counts['unverified']} 次"
            ),
            (
                f"已验证准确率 {ratio(counts['correct'], verified)}"
                f"  ·  全部预测正确确认率 {ratio(counts['correct'], attempted)}"
                f"  ·  已完成验证率 {ratio(verified, attempted)}"
                f"  ·  未验证比例 {ratio(counts['unverified'], attempted)}"
            ),
            (
                f"实际已上屏的静态误预测 {visible_outcomes['same_as_previous']} 次"
                f"  ·  上屏后取消 {visible_outcomes['unverified'] + visible_outcomes['same_as_previous']} 次"
            ),
            "",
            "换句与定位",
            f"OCR 轮廓代次变化 {turns['ocr_generations']} 次",
            breakdown(TURN_LABELS, turns),
            f"待验证预测取消 {sum(cancels.values())} 次",
            breakdown(CANCEL_LABELS, cancels),
            "OCR 丢弃与重试（按尝试计数）",
            breakdown(DISCARD_LABELS, discards),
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
