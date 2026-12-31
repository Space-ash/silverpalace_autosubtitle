"""The OCR worker owns this lazy, read-only connection for one listening run."""

import logging
import sqlite3

from .database import Library, default_path
from .dialogue_tracker import Context
from .matcher import Matcher
from .model import Match


class Resolver:
    def __init__(self, path=None, player="", gender=""):
        self.path = path or default_path()
        self.player = player
        self.gender = gender
        self.library = None
        self.matcher = None
        self.scene_key = None
        self.scene = {}

    def __call__(self, reading, scene=None):
        player = self.player or (scene.player if isinstance(scene, Context) else "")
        if self.library is None:
            if not self.path.is_file():
                return Match("未导入台词库")
            try:
                self.library = Library(self.path)
            except sqlite3.Error:
                self.close()
                return Match("台词库无法读取，请重新导入")
        if self.matcher is None or self.matcher.player != player:
            try:
                self.matcher = Matcher(self.library, player, self.gender)
            except sqlite3.Error:
                self.close()
                return Match("台词库无法读取，请重新导入")
        return self.matcher.resolve(
            reading.text,
            reading.confidence,
            reading.speaker,
            story=scene if isinstance(scene, Context) else None,
            scene=scene if isinstance(scene, str) else None,
        )

    def load_scene(self, position):
        if position.scene_key != self.scene_key:
            try:
                self.scene = self.library.load_scene(*position.scene_key)
            except (ValueError, sqlite3.Error) as exc:
                logging.getLogger(__name__).warning("scene graph: %s", type(exc).__name__)
                self.scene = {}
            self.scene_key = position.scene_key
        return self.scene

    def close(self):
        if self.library:
            self.library.close()
            self.library = self.matcher = None
            self.scene_key, self.scene = None, {}
