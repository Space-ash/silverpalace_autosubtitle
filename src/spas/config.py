"""Versioned desktop preferences, independent of the dialogue database."""

import logging
import os
import re
import shutil
from dataclasses import dataclass, replace
from pathlib import Path
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QSettings

from .database import default_path
from .geometry import DEFAULT_CHINESE, DEFAULT_ENGLISH, Rect, SubtitleStyle
from .shortcuts import ACTIONS, Action, native_binding, shortcut

VERSION = 4
BACKEND_IDS = ("wgc", "dxgi", "bitblt")
GENDERS = ("", "M", "F")
ROI_WIDTH = (35, 98)
ROI_CENTER = (55, 95)
DEFAULT_ROI_CENTER = DEFAULT_CHINESE[2] * 100
ROI_HEIGHT = (6, 18)
ENGLISH_WIDTH = (30, 98)
ENGLISH_HEIGHT = (4, 20)
PERCENT = (0, 100)
REFERENCE_CANVASES = (Rect(0, 0, 2560, 1440), Rect(0, 0, 1920, 1200))
WINDOW_WIDTH = (560, 8192)
WINDOW_HEIGHT = (380, 8192)
RESOURCES = Path(__file__).with_name("resources")
STYLE = SubtitleStyle()
THEME_IDS = ("gold", "mist", "pine", "warm")
FIT_IDS = ("crop", "contain")
CLOSE_IDS = ("ask", "tray", "exit")
DEFAULT_REPOSITORY = "mc-ctrl/SilverPalaceWiki"


@dataclass(frozen=True)
class Preferences:
    backend: str = "wgc"
    process: str = ""
    predict: bool = True
    roi_width: int = round(DEFAULT_CHINESE[0] * 100)
    roi_center: float = DEFAULT_ROI_CENTER
    roi_height: int = round(DEFAULT_CHINESE[1] * 100)
    name: str = ""
    gender: str = ""
    width: int = 920
    height: int = 700
    english_width: int = round(DEFAULT_ENGLISH[0] * 100)
    english_height: float = DEFAULT_ENGLISH[1] * 100
    english_x: float = 50.0
    english_y: float = DEFAULT_ENGLISH[2] * 100
    font: str = STYLE.font
    size: int = STYLE.size
    color: str = STYLE.color
    stroke: int = STYLE.stroke
    stroke_color: str = STYLE.stroke_color
    background: int = STYLE.background
    lines: int = STYLE.lines
    pause_key: str = ACTIONS[Action.PAUSE][2]
    hide_key: str = ACTIONS[Action.HIDE][2]
    recognize_key: str = ACTIONS[Action.RECOGNIZE][2]
    theme: str = "gold"
    background_asset: str = ""
    background_fit: str = "crop"
    background_mask: int = 78
    close_behavior: str = "ask"
    repository: str = DEFAULT_REPOSITORY
    branch: str = "main"
    online: bool = False
    auto_check: bool = False
    auto_download: bool = False
    fixed: bool = False
    app_auto_check: bool = True

    def crop(self, client):
        roi = client.region(self.roi_width / 100, self.roi_height / 100, self.roi_center / 100)
        return replace(roi, h=min(roi.h, client.y + client.h - roi.y))

    def english(self, client):
        box = client.region(
            self.english_width / 100, self.english_height / 100, self.english_y / 100
        )
        dx = round(client.w * self.english_x / 100) - client.w // 2
        return replace(box, x=box.x + dx)

    def safe_english(self, client, *, adjust=False):
        return client.safe_english(self.english(client), self.crop(client), adjust=adjust)

    @property
    def style(self):
        return SubtitleStyle(
            self.font,
            self.size,
            self.color,
            self.stroke,
            self.stroke_color,
            self.background,
            self.lines,
        )

    def shortcuts(self):
        return {action: getattr(self, field) for action, (field, _, _) in ACTIONS.items()}


def integer(bounds):
    def parse(value):
        number = int(str(value))
        if not bounds[0] <= number <= bounds[1]:
            raise ValueError(value)
        return number

    return parse


def decimal(bounds):
    def parse(value):
        number = float(str(value))
        if not bounds[0] <= number <= bounds[1] or number != round(number, 1):
            raise ValueError(value)
        return number

    return parse


def choice(values):
    def parse(value):
        if value not in values:
            raise ValueError(value)
        return value

    return parse


def short_text(limit, forbidden=""):
    def parse(value):
        if (
            not isinstance(value, str)
            or len(value) > limit
            or any(ord(char) < 32 or char in forbidden for char in value)
        ):
            raise ValueError(value)
        return value.strip()

    return parse


def boolean(value):
    value = str(value).lower()
    return {"true": True, "false": False, "1": True, "0": False}[value]


def color(value):
    if not isinstance(value, str) or len(value) != 7 or not value.startswith("#"):
        raise ValueError(value)
    if any(char not in "0123456789abcdefABCDEF" for char in value[1:]):
        raise ValueError(value)
    return value.lower()


def font_name(value):
    if isinstance(value, str) and re.fullmatch(r"user:[a-f0-9]{64}", value):
        return value
    name = short_text(120, "\\/:")(value)
    if not name:
        raise ValueError(value)
    return name


def pattern(expression):
    def parse(value):
        if not isinstance(value, str) or not re.fullmatch(expression, value):
            raise ValueError(value)
        return value

    return parse


SCHEMA = {
    "backend": ("capture/backend", choice(BACKEND_IDS)),
    "process": ("game/process", short_text(260, '\\/:*?"<>|')),
    "predict": ("dialogue/predict", boolean),
    "roi_width": ("region/width", integer(ROI_WIDTH)),
    "roi_center": ("region/center", decimal(ROI_CENTER)),
    "roi_height": ("region/height", integer(ROI_HEIGHT)),
    "name": ("player/name", short_text(48)),
    "gender": ("player/gender", choice(GENDERS)),
    "width": ("window/width", integer(WINDOW_WIDTH)),
    "height": ("window/height", integer(WINDOW_HEIGHT)),
    "english_width": ("english/width", integer(ENGLISH_WIDTH)),
    "english_height": ("english/height", decimal(ENGLISH_HEIGHT)),
    "english_x": ("english/x", decimal(PERCENT)),
    "english_y": ("english/y", decimal(PERCENT)),
    "font": ("style/font", font_name),
    "size": ("style/font_px", integer((12, 96))),
    "color": ("style/color", color),
    "stroke": ("style/outline_px", integer((0, 10))),
    "stroke_color": ("style/outline_color", color),
    "background": ("style/background_opacity", integer(PERCENT)),
    "lines": ("style/max_lines", integer((1, 2))),
    "pause_key": ("hotkeys/pause", shortcut),
    "hide_key": ("hotkeys/hide", shortcut),
    "recognize_key": ("hotkeys/recognize", shortcut),
    "theme": ("panel/theme", choice(THEME_IDS)),
    "background_asset": ("panel/background", pattern(r"(?:[0-9a-f]{32}\.jpg)?")),
    "background_fit": ("panel/background_fit", choice(FIT_IDS)),
    "background_mask": ("panel/background_mask", integer(PERCENT)),
    "close_behavior": ("panel/close", choice(CLOSE_IDS)),
    "repository": ("wiki/repository", pattern(r"[A-Za-z0-9_-]{1,64}/[A-Za-z0-9_.-]{1,100}")),
    "branch": ("wiki/branch", pattern(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,99}")),
    "online": ("wiki/online", boolean),
    "auto_check": ("wiki/auto_check", boolean),
    "auto_download": ("wiki/auto_download", boolean),
    "fixed": ("wiki/fixed", boolean),
    "app_auto_check": ("application/auto_check", boolean),
}
SCHEMA_KEYS = {key for key, _ in SCHEMA.values()}
PRIVATE = {
    "name",
    "gender",
    "process",
    "background_asset",
    "repository",
    "branch",
    "online",
    "auto_check",
    "auto_download",
    "fixed",
    "app_auto_check",
}


def read_ini(path):
    path.read_text(encoding="utf-8-sig")
    settings = QSettings(str(path), QSettings.IniFormat)
    raw = {key: settings.value(key) for key in settings.allKeys()}
    if settings.status() != QSettings.NoError:
        raise ValueError("无法解析 INI")
    return raw


def version_of(raw):
    return integer((0, 2**31 - 1))(raw.get("version", "0"))


def migrate(raw, version):
    # The unversioned QSettings keys for the player already use the v1 names.
    # New versions add keys, so explicit values survive each migration.
    for next_version in range(version + 1, VERSION + 1):
        raw["version"] = next_version
    return raw


def decode(raw, defaults):
    values, invalid = {}, set()
    for field, (key, parse) in SCHEMA.items():
        if key in raw:
            try:
                values[field] = parse(raw[key])
            except (TypeError, ValueError, KeyError):
                invalid.add(field)
    return replace(defaults, **values), invalid


def duplicate_shortcuts(preferences):
    used = set()
    duplicates = set()
    for action, value in preferences.shortcuts().items():
        if value:
            binding = native_binding(value)
            if binding in used:
                duplicates.add(ACTIONS[action][0])
            used.add(binding)
    return duplicates


def write_ini(path, raw):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, suffix=".ini", delete=False) as temp:
        temporary = Path(temp.name)
    try:
        settings = QSettings(str(temporary), QSettings.IniFormat)
        for key, value in raw.items():
            settings.setValue(key, value)
        settings.sync()
        if settings.status() != QSettings.NoError:
            raise OSError("QSettings sync failed")
        del settings
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def bundled_defaults():
    raw = read_ini(RESOURCES / "config.default.ini")
    defaults, invalid = decode(raw, Preferences())
    if (
        invalid
        or duplicate_shortcuts(defaults)
        or version_of(raw) != VERSION
        or not SCHEMA_KEYS <= raw.keys()
        or any(not defaults.safe_english(client) for client in REFERENCE_CANVASES)
    ):
        raise ValueError("无效的默认配置")
    return defaults


class Config:
    def __init__(self, path=None):
        self.path = Path(path) if path is not None else default_path().with_name("config.ini")
        try:
            self.defaults = bundled_defaults()
        except (OSError, ValueError):
            logging.getLogger(__name__).warning("default INI unavailable")
            self.defaults = Preferences()
        self.saved = self.defaults
        self.extra = {}
        self.overrides = set()
        self.notice = ""
        self.error = ""
        self.read_only = False
        self.load()

    def load(self):
        try:
            raw = read_ini(self.path)
        except FileNotFoundError:
            self.save(self.defaults, force=True)
            return
        except ValueError:
            if self.back_up():
                self.save(self.defaults, force=True)
            return
        except OSError:
            self.read_only = True
            self.error = "无法读取配置。本次使用默认设置。"
            return

        try:
            version = version_of(raw)
        except ValueError:
            version = -1
        if version > VERSION:
            self.read_only = True
            self.notice = "配置由较新版本创建。本次使用默认设置，保留原文件。"
            return
        migrating = 0 <= version < VERSION
        backed_up = migrating and self.back_up(repair=False)
        if migrating:
            raw.setdefault("style/font", "Segoe UI")
        raw = migrate(raw, max(0, version))
        preferences, invalid = decode(raw, self.defaults)
        # Resolve duplicates in action order. If the default itself conflicts,
        # leave the offending binding cleared so the other action still works.
        while duplicates := duplicate_shortcuts(preferences):
            field = next(iter(sorted(duplicates)))
            invalid.add(field)
            preferred = getattr(self.defaults, field)
            candidate = replace(preferences, **{field: preferred})
            preferences = (
                replace(preferences, **{field: ""})
                if field in duplicate_shortcuts(candidate)
                else candidate
            )
        self.saved = preferences
        self.extra = {k: v for k, v in raw.items() if k not in SCHEMA_KEYS and k != "version"}
        self.overrides = {f for f, (key, _) in SCHEMA.items() if key in raw and f not in invalid}
        if invalid or version != VERSION:
            if migrating and not backed_up:
                return
            if not migrating and not self.back_up(repair=bool(invalid) or version < 0):
                return
            if invalid and backed_up:
                self.notice = "已备份并迁移旧配置，其中的无效项目已恢复默认值。"
            self.save(self.saved, force=True)

    def back_up(self, *, repair=True):
        prefix = "config.invalid-" if repair else "config.previous-"
        try:
            with (
                self.path.open("rb") as source,
                NamedTemporaryFile(
                    dir=self.path.parent, prefix=prefix, suffix=".ini", delete=False
                ) as backup,
            ):
                shutil.copyfileobj(source, backup)
        except OSError:
            self.read_only = True
            self.error = "无法备份原配置。本次修改只在当前运行中生效。"
            return False
        if repair:
            self.notice = f"已修复无效的设置。原配置备份为 {Path(backup.name).name}。"
        return True

    def save(self, preferences, *, force=False, clear=()):
        if self.read_only:
            return False
        if preferences == self.saved and not force and not self.error and not clear:
            return True
        try:
            if duplicate_shortcuts(preferences):
                raise ValueError("duplicate hotkeys")
            raw = {**self.extra, "version": VERSION}
            explicit = self.overrides.difference(clear)
            overrides = set()
            for field, (key, parse) in SCHEMA.items():
                value = parse(getattr(preferences, field))
                if value != getattr(self.defaults, field) or field in explicit:
                    raw[key] = value
                    overrides.add(field)
            write_ini(self.path, raw)
        except (OSError, TypeError, ValueError, KeyError) as exc:
            logging.getLogger(__name__).warning("config save: %s", type(exc).__name__)
            self.error = "无法保存设置。本次修改只在当前运行中生效。"
            return False
        self.saved, self.overrides = preferences, overrides
        self.error = ""
        return True

    def prepare_import(self, path, current):
        raw = read_ini(path)
        version = version_of(raw)
        if version > VERSION:
            raise ValueError("此文件由较新版本创建。")
        if not SCHEMA_KEYS.intersection(raw):
            raise ValueError("没有可导入的设置。")
        # Backgrounds and networking are machine-local and require explicit UI choices.
        for field in PRIVATE - {"name", "gender", "process"}:
            raw.pop(SCHEMA[field][0], None)
        candidate, invalid = decode(migrate(raw, version), current)
        if invalid or duplicate_shortcuts(candidate):
            raise ValueError("有无效值或重复快捷键，请检查导入文件。")
        if any(not candidate.safe_english(client, adjust=True) for client in REFERENCE_CANVASES):
            raise ValueError("英文框和中文区域没有足够的安全间距。")
        return candidate

    def export(self, path, preferences):
        if path.resolve() in (self.path.resolve(), default_path().resolve()):
            raise ValueError("请选择单独的导出文件。")
        if path.suffix.casefold() != ".ini":
            raise ValueError("导出文件须使用 .ini 扩展名。")
        write_ini(
            path,
            {
                "version": VERSION,
                **{
                    key: parse(getattr(preferences, field))
                    for field, (key, parse) in SCHEMA.items()
                    if field not in PRIVATE
                    and not (field == "font" and preferences.font.startswith("user:"))
                },
            },
        )
