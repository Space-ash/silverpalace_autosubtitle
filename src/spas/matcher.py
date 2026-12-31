import re
import unicodedata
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
        and (not speaker or speaker_key(speaker) in speaker_aliases(row, player, ""))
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


PLAYER_MARKERS = ("{PlayerName}", "{name}")
DETECTIVE_TITLES = ("侦探", "detective")


def speaker_key(name):
    value = unicodedata.normalize("NFKC", name).casefold()
    return "".join(
        ch for ch in value if not ch.isspace() and unicodedata.category(ch)[0] not in "PC"
    )


def speaker_aliases(line, player, gender):
    name = expand(line.speaker, player, gender)
    aliases = set()
    if name and "{" not in name and "<" not in name:
        aliases.add(speaker_key(name))
    if line.speaker_id == "1" or any(marker in line.speaker for marker in PLAYER_MARKERS):
        aliases.update(DETECTIVE_TITLES)
        if player:
            key = speaker_key(player)
            if key:
                aliases.add(key)
                for title in DETECTIVE_TITLES:
                    aliases.update((key + title, title + key))
    return aliases


def slot_bounds(key, parts):
    start, end = parts
    stop = len(key) - len(end)
    if stop > len(start) and key.startswith(start) and key.endswith(end):
        return len(start), stop
    return None


def recover_name(text, key, bounds):
    # Recover original casing and spaces rather than displaying the search key.
    text = unicodedata.normalize("NFKC", text)
    chunks = [normalize(ch) for ch in text]
    if "".join(chunks) != key:
        return None
    indices = [i for i, chunk in enumerate(chunks) for _ in chunk]
    start, end = bounds
    name = text[indices[start] : indices[end - 1] + 1]
    if not (
        2 <= len(name) <= 24
        and name[0].isalpha()
        and all(ch.isalnum() or ch in " ·・-’'" for ch in name)
        and sum(ch in " ·・-’'" for ch in name) <= 3
    ):
        return None
    letters = [ch for ch in name if ch.isalnum()]
    if len(letters) > 8 and all(unicodedata.east_asian_width(ch) in "FW" for ch in letters):
        return None
    return name


class Matcher:
    def __init__(self, catalog, player="", gender=""):
        self.catalog = catalog
        self.player = player
        self.gender = gender
        self.templates = {}
        self.fixed_templates = []
        for item in catalog.templates():
            parts = self.fixed_parts(item)
            if parts:
                self.fixed_templates.append((parts, item))
            zh = expand(item.zh, player, gender)
            if "{" not in zh and "<" not in zh:
                row = replace(item, zh=zh)
                self.templates.setdefault(normalize(zh), []).append(row)

    def fixed_parts(self, row):
        source = expand(row.zh, "", self.gender)
        for marker in PLAYER_MARKERS:
            if source.count(marker) == 1:
                start, end = map(normalize, source.split(marker))
                if len(start) + len(end) >= 5 and not any(c in start + end for c in "{<"):
                    return start, end
        return None

    def verifies_template(self, key, parts):
        bounds = slot_bounds(key, parts)
        return bool(
            bounds
            and self.player
            and bounds[1] - bounds[0] <= 48
            and speaker_key(key[slice(*bounds)]) == speaker_key(self.player)
        )

    def infer_player(self, text, key, confidence, speaker, story):
        scope = story.scene if story and story.trusted else None
        if confidence < (0.975 if scope else 0.985):
            return None
        hits = []
        for parts, row in self.fixed_templates:
            if not row.position or (scope and row.position.scene_key != scope):
                continue
            if sum(map(len, parts)) < (7 if scope else 9):
                continue
            bounds = slot_bounds(key, parts)
            if bounds and (name := recover_name(text, key, bounds)):
                hits.append((row, name))
        if len(hits) != 1:
            return None
        row, name = hits[0]
        if speaker and speaker not in speaker_aliases(row, name, self.gender):
            return None
        zh, en = (expand(value, name, self.gender) for value in (row.zh, row.en))
        if not en or any(marker in zh or marker in en for marker in ("{", "<Gender")):
            return None
        return Match(
            "固定正文精确匹配 · 会话姓名",
            100,
            replace(row, zh=zh, en=en),
            row.scene,
            position=row.position,
            needs_speaker=True,
            scene_key=row.position.scene_key,
            inferred_player=name,
        )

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
        name = speaker_key(speaker)
        branches = (
            [
                replace(row, zh=zh)
                for row in story.branches
                if (zh := expand(row.zh, self.player, self.gender))
                and (
                    normalize(zh) == key
                    or (
                        confidence >= 0.94
                        and (parts := self.fixed_parts(row))
                        and self.verifies_template(key, parts)
                    )
                )
                and (not name or name in speaker_aliases(row, self.player, self.gender))
            ]
            if story
            else []
        )
        rows = branches or (self.catalog.find(key) + self.templates.get(key, []))
        if not rows and confidence >= 0.94:
            if self.player:
                rows = [
                    replace(row, zh=expand(row.zh, self.player, self.gender))
                    for parts, row in self.fixed_templates
                    if self.verifies_template(key, parts)
                ]
            elif inferred := self.infer_player(text, key, confidence, name, story):
                return inferred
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
        needs_speaker = bool(
            branches or len({(r.speaker_id, speaker_key(r.speaker)) for r in rows}) > 1
        )
        if name:
            named = [r for r in rows if name in speaker_aliases(r, self.player, self.gender)]
            if named and len(rows) > 1:
                rows = named
                reason += " · 说话人"
            elif (
                not named
                and any(r.speaker for r in rows)
                and not (
                    score == 100
                    and len(rows) == 1
                    and any(marker in rows[0].speaker for marker in PLAYER_MARKERS)
                    and not self.player
                )
            ):
                return Match("说话人与候选冲突", score)
        if branches:
            reason += " · 分支首句"
        if len(rows) > 1 and ((story and story.trusted) or scene):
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
