import re
from dataclasses import replace

from rapidfuzz import fuzz, process

from .model import Line, Match, normalize

SAMPLE = (
    Line("demo-1", "今晚的月亮很美。", "The moon is beautiful tonight."),
    Line("demo-2", "我们明天再见。", "See you tomorrow."),
    Line("demo-3", "再见。", "Goodbye.", "小禾"),
    Line("demo-4", "再见。", "Farewell.", "阿星"),
    Line("demo-5", "欢迎回来，{name}。", "Welcome back, {name}."),
)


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


def expand(text, player, gender):
    if player:
        text = text.replace("{PlayerName}", player).replace("{name}", player)
    if gender in ("M", "F"):
        text = re.sub(
            r"<Gender M=\{([^}]*)\} F=\{([^}]*)\}>", lambda m: m[1 if gender == "M" else 2], text
        )
        text = re.sub(
            r"\{PlayerGender\}\|gender\(([^,()]*),([^,()]*)(?:,[^()]*)?\)",
            lambda m: m[1 if gender == "M" else 2],
            text,
        )
    return text


class Matcher:
    def __init__(self, catalog, player="", gender=""):
        self.catalog = catalog
        self.player = player
        self.gender = gender
        self.templates = {}
        for item in catalog.templates():
            zh = expand(item.zh, player, gender)
            if "{" not in zh and "<" not in zh:
                self.templates.setdefault(normalize(zh), []).append(replace(item, zh=zh))

    def resolve(self, text, confidence, speaker="", scene=None, *, story=None):
        key = normalize(text)
        if not key:
            return Match("没有识别到文字", retry=True)
        if not (0.80 <= confidence <= 1) or (len(key) < 5 and confidence < 0.94):
            return Match("OCR 置信度不足", retry=True)
        if story and any(
            normalize(expand(option, self.player, self.gender)) == key for option in story.options
        ):
            return Match("等待选项后的对白", choice_visible=True)
        branches = (
            [
                row
                for row in story.branches
                if normalize(expand(row.zh, self.player, self.gender)) == key
            ]
            if story
            else []
        )
        if speaker:
            branches = [row for row in branches if normalize(row.speaker) == normalize(speaker)]
        rows = branches or (self.catalog.find(key) + self.templates.get(key, []))
        reason = "精确匹配"
        score = 100.0
        if not rows:
            if len(key) < 8:
                return Match("短句未精确命中", retry=True)
            choices = process.extract(key, self.catalog.keys(), scorer=fuzz.ratio, limit=2)
            if not choices:
                return Match("无候选")
            best, score, _ = choices[0]
            if score < 89 or confidence < 0.86:
                return Match("模糊匹配分数不足", score, retry=True)
            if len(choices) > 1 and score - choices[1][1] < 5:
                return Match("相似候选分差不足", score)
            # Never complete an unfinished prefix or a fragment with a guessed ending.
            if (
                best.startswith(key)
                or best.endswith(key)
                or key.startswith(best)
                or key.endswith(best)
            ):
                return Match("可能仍在逐字显示", score)
            rows = self.catalog.find(best)
            reason = "模糊匹配"
        if not rows:
            return Match("未命中", score)
        needs_speaker = bool(branches or len({normalize(r.speaker) for r in rows}) > 1)
        if speaker:
            named = [r for r in rows if normalize(r.speaker) == normalize(speaker)]
            if named and len(rows) > 1:
                rows = named
                reason += " · 说话人"
            elif not named and any(r.speaker for r in rows):
                return Match("说话人与候选冲突", score)
        if branches:
            reason += " · 分支首句"
        if len(rows) > 1 and (story or scene):
            local = [
                r
                for r in rows
                if (
                    r.position and r.position.scene_key == story.scene
                    if story
                    else r.scene == scene
                )
            ]
            if local:
                rows = local
                reason += " · 场景"
        if len({r.en for r in rows}) > 1:
            return Match("同文异译，无法消歧", score, ambiguous=True, needs_speaker=needs_speaker)
        line = rows[0]
        en = expand(line.en, self.player, self.gender)
        if not en.strip():
            return Match("英文缺失", score)
        if "{" in en or "<Gender" in en:
            return Match("占位符未确定", score)
        context = line.scene if len({r.scene for r in rows}) == 1 else ""
        positions = {row.position for row in rows}
        position = line.position if len(positions) == 1 else None
        scopes = {row.position.scene_key if row.position else None for row in rows}
        return Match(
            reason,
            score,
            replace(line, en=en, position=position),
            context,
            position=position,
            needs_speaker=needs_speaker,
            scene_key=next(iter(scopes)) if len(scopes) == 1 else None,
        )
