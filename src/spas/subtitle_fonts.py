"""Process-local subtitle faces and the user's managed font copies."""

import json
import os
import re
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
from string import ascii_letters, digits, punctuation
from tempfile import NamedTemporaryFile

from PySide6.QtCore import QByteArray
from PySide6.QtGui import QFontDatabase, QGuiApplication, QRawFont

FONT_ROOT = Path(__file__).with_name("resources") / "fonts"
DEFAULT_FONT = "Lato"
EXPECTED_FAMILIES = ("Lato", "Atkinson Hyperlegible", "Poppins", "Crimson Text", "Cousine")
MAX_FONT_BYTES = 16 * 1024**2
MAX_USER_FONTS = 32
REQUIRED_GLYPHS = ascii_letters + digits + punctuation + " “”—’"
FONT_EXTENSIONS = {".ttf", ".otf"}
FILE_ID = re.compile(r"[a-f0-9]{64}\.(?:ttf|otf)")


@dataclass(frozen=True)
class Face:
    family: str
    style: str
    raw: QRawFont
    registration: int
    digest: str
    path: Path


def read_font(path):
    with path.open("rb") as stream:
        data = stream.read(MAX_FONT_BYTES + 1)
    if len(data) > MAX_FONT_BYTES:
        raise ValueError("字体文件不能超过 16 MiB。")
    if data[:4] not in (b"\0\1\0\0", b"OTTO"):
        raise ValueError("请选择有效的单字型 TTF 或 OTF 字体。")
    return data


def inspect_font(data):
    raw = QRawFont(QByteArray(data), 32)
    if not raw.isValid():
        raise ValueError("字体文件无法读取。")
    if not all(raw.glyphIndexesForString(REQUIRED_GLYPHS)):
        raise ValueError("字体缺少英文、数字或常用标点。")
    return raw


def register(path, data, raw, digest):
    registration = QFontDatabase.addApplicationFontFromData(QByteArray(data))
    families = QFontDatabase.applicationFontFamilies(registration) if registration >= 0 else ()
    if len(families) != 1 or not families[0].strip() or len(families[0]) > 120:
        if registration >= 0:
            QFontDatabase.removeApplicationFont(registration)
        raise ValueError("无法确定字体的唯一字族。")
    return Face(families[0], raw.styleName(), raw, registration, digest, path)


@lru_cache(maxsize=1)
def app_fonts(app):
    """Share the registered built-in faces for the lifetime of this application."""
    system = {family.casefold(): family for family in QFontDatabase.families()}
    try:
        catalog = json.loads((FONT_ROOT / "catalog.json").read_text(encoding="utf-8"))["fonts"]
        if tuple(item["family"] for item in catalog) != EXPECTED_FAMILIES:
            raise ValueError("Invalid font catalog")
    except (OSError, ValueError, KeyError, TypeError):
        return system, {}, EXPECTED_FAMILIES
    faces, missing = {}, []
    for item in catalog:
        path = FONT_ROOT / item["file"]
        try:
            data = read_font(path)
            digest = sha256(data).hexdigest()
            if digest != item["sha256"]:
                raise ValueError("字体散列不符。")
            raw = inspect_font(data)
            if (raw.familyName(), raw.styleName(), raw.weight()) != (
                item["face"],
                item["style"],
                item["weight"],
            ):
                raise ValueError("字体身份不符。")
            face = register(path, data, raw, digest)
            faces[item["family"]] = face
        except (OSError, ValueError, KeyError, TypeError):
            missing.append(item["family"])
    return system, faces, tuple(missing)


def builtin_fonts():
    return app_fonts(QGuiApplication.instance())


class FontLibrary:
    def __init__(self, root):
        self.root = root / "fonts"
        self.system, self.builtins, self.missing = builtin_fonts()
        self.imported = {}
        self.unavailable = 0
        for path in sorted(self.root.glob("*")):
            if not FILE_ID.fullmatch(path.name):
                continue
            try:
                if len(self.imported) >= MAX_USER_FONTS or path.resolve() != path.absolute():
                    raise ValueError("无效的字体库路径。")
                data = read_font(path)
                digest = sha256(data).hexdigest()
                if digest != path.stem or f"user:{digest}" in self.imported:
                    raise ValueError("字体存档散列不符。")
                self.add(path, data, digest)
            except (OSError, ValueError):
                self.unavailable += 1

    def add(self, path, data, digest):
        raw = inspect_font(data)
        face = register(path, data, raw, digest)
        family = face.family.casefold()
        names = self.system.keys() | {f.family.casefold() for f in self.builtins.values()}
        if family in names or any(
            existing.family.casefold() == family for existing in self.imported.values()
        ):
            QFontDatabase.removeApplicationFont(face.registration)
            raise ValueError("已有同名字族。请选择名称不同的字体。")
        key = f"user:{digest}"
        self.imported[key] = face
        return key

    def import_font(self, source):
        suffix = source.suffix.casefold()
        if suffix not in FONT_EXTENSIONS:
            raise ValueError("仅支持 TTF 和 OTF 字体。")
        data = read_font(source)
        digest = sha256(data).hexdigest()
        key = f"user:{digest}"
        if key in self.imported:
            return key
        if len(self.imported) >= MAX_USER_FONTS:
            raise ValueError("已达到 32 款自定义字体的上限。")
        self.root.mkdir(parents=True, exist_ok=True)
        if self.root.resolve() != self.root.absolute():
            raise ValueError("字体目录不能使用链接。")
        target = self.root / f"{digest}{suffix}"
        self.add(target, data, digest)
        temporary = None
        try:
            with NamedTemporaryFile(dir=self.root, suffix=".part", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(data)
            os.replace(temporary, target)
        except OSError:
            QFontDatabase.removeApplicationFont(self.imported.pop(key).registration)
            raise
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
        return key

    def remove(self, key):
        face = self.imported[key]
        face.path.unlink(missing_ok=True)
        QFontDatabase.removeApplicationFont(face.registration)
        del self.imported[key]

    def resolve(self, key):
        return resolve_font(key, self.system, self.builtins, self.imported)

    def signature(self, key):
        face, system = self.resolve(key)
        return face.digest if face else system

    def close(self):
        for face in self.imported.values():
            QFontDatabase.removeApplicationFont(face.registration)
        self.imported.clear()

    @property
    def fallback(self):
        return (
            DEFAULT_FONT if DEFAULT_FONT in self.builtins else next(iter(self.builtins), "Segoe UI")
        )


def resolve_font(key, system, builtins, imported):
    face = builtins.get(key) or imported.get(key)
    if face is not None:
        return face, ""
    if key not in EXPECTED_FAMILIES and key.casefold() in system:
        return None, system[key.casefold()]
    fallback = builtins.get(DEFAULT_FONT) or next(iter(builtins.values()), None)
    return fallback, "Segoe UI" if fallback is None else ""
