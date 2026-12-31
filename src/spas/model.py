"""Shared data types. Text normalization never changes the displayed English."""

import re
import unicodedata
from dataclasses import dataclass


def normalize(text):
    value = unicodedata.normalize("NFKC", text)
    return re.sub(r"[\s\u200b\ufeff。.…，,!?、;:~“”\"‘’'—·「」【】（）()\[\]]+", "", value)


@dataclass(frozen=True)
class Position:
    task: str
    scene: str
    path: str

    @property
    def scene_key(self):
        return self.task, self.scene


@dataclass(frozen=True)
class Line:
    id: str
    zh: str
    en: str
    speaker: str = ""
    scene: str = ""
    position: Position | None = None
    speaker_id: str = ""


@dataclass(frozen=True)
class Match:
    reason: str
    score: float = 0.0
    line: Line | None = None
    scene: str = ""
    retry: bool = False
    ambiguous: bool = False
    position: Position | None = None
    needs_speaker: bool = False
    choice_visible: bool = False
    scene_key: tuple[str, str] | None = None
    inferred_player: str = ""
