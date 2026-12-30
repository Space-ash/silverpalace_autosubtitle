"""The OCR worker owns this lazy, read-only connection for one listening run."""

import sqlite3

from .database import Library, default_path
from .matcher import Matcher
from .model import Match


class Resolver:
    def __init__(self, path=None, player="", gender=""):
        self.path = path or default_path()
        self.player = player
        self.gender = gender
        self.library = None
        self.matcher = None

    def __call__(self, reading, scene=None):
        if self.matcher is None:
            if not self.path.is_file():
                return Match("未导入台词库")
            try:
                self.library = Library(self.path)
                self.matcher = Matcher(self.library, self.player, self.gender)
            except sqlite3.Error:
                self.close()
                return Match("台词库无法读取，请重新导入")
        return self.matcher.resolve(reading.text, reading.confidence, reading.speaker, scene)

    def close(self):
        if self.library:
            self.library.close()
            self.library = self.matcher = None
