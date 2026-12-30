"""Fictional local dialogue only. Do not guess when evidence is ambiguous."""

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Line:
    id: str
    zh: str
    en: str
    speaker: str = ""


SAMPLE = (
    Line("demo-1", "今晚的月亮很美。", "The moon is beautiful tonight."),
    Line("demo-2", "我们明天再见。", "See you tomorrow."),
    Line("demo-3", "再见。", "Goodbye.", "小禾"),
    Line("demo-4", "再见。", "Farewell.", "阿星"),
    Line("demo-5", "欢迎回来，{name}。", "Welcome back, {name}."),
)


def normalize(text):
    return re.sub(r"[\s。.…]+", "", unicodedata.normalize("NFKC", text))


def lookup(zh, confidence, lines=SAMPLE, speaker="", player=""):
    if not normalize(zh):
        return None, "没有识别到文字"
    if not 0.85 <= confidence <= 1:
        return None, "识别置信度偏低"
    hits = [
        row
        for row in lines
        if (player or "{name}" not in row.zh)
        and normalize(row.zh.replace("{name}", player)) == normalize(zh)
        and (not speaker or normalize(row.speaker) == normalize(speaker))
    ]
    if not hits:
        return None, "样本未命中"
    if len({row.en for row in hits}) > 1:
        return None, "同文异译，需更多上下文"
    row = hits[0]
    if not row.en.strip() or ("{name}" in row.en and not player):
        return None, "英文缺失或占位符未知"
    return Line(row.id, row.zh, row.en.replace("{name}", player), row.speaker), "样本命中"
