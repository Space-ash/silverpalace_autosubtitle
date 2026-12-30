from PySide6.QtWidgets import QApplication

from spas.matcher import Matcher
from spas.model import Line, normalize
from spas.overlay import wrap_text


class Catalog:
    def __init__(self, *rows):
        self.rows = rows

    def find(self, key):
        return [r for r in self.rows if normalize(r.zh) == key]

    def keys(self):
        return list(dict.fromkeys(normalize(r.zh) for r in self.rows))

    def templates(self):
        return [r for r in self.rows if "{" in r.zh]


def test_fuzzy_and_ambiguous():
    a = Line("1", "我们明天一起去海边的小镇。", "Let's go to the seaside town tomorrow.")
    b = Line("2", "我们明天一起去河边的小镇。", "Let's go to the riverside town tomorrow.")
    matcher = Matcher(Catalog(a, b))
    assert matcher.resolve("我们明天 一起去海边的小镇…", 0.94).line == a
    assert matcher.resolve("我们明天一起去湖边的小镇", 0.99).line is None
    assert matcher.resolve("我们明天一起去海边的小", 0.99).line is None
    assert matcher.resolve("我们明天一起去海边的小真", 0.98).line == a
    assert matcher.resolve("我们明天", 0.95).line is None


def test_context_only_breaks_ties():
    a = Line("1", "再见。", "Bye!", "甲", "scene1")
    b = Line("2", "再见！", "Farewell.", "乙", "scene2")
    matcher = Matcher(Catalog(a, b))
    assert matcher.resolve("再见", 1).line is None
    assert matcher.resolve("再见", 1, "甲").line == a
    assert matcher.resolve("再见", 1, scene="scene2").line == b
    assert matcher.resolve("再见", 0.89, "甲").line is None
    assert matcher.resolve("你好", 1, scene="scene2").line is None


def test_placeholders():
    row = Line("3", "欢迎回来，{PlayerName}。", "Welcome back, {PlayerName}.")
    book = Catalog(row)
    assert Matcher(book).resolve("欢迎回来，小鱼", 1).line is None
    assert Matcher(book, "小鱼").resolve("欢迎回来，小鱼", 1).line.en == "Welcome back, 小鱼."


def test_long_english():
    app = QApplication.instance() or QApplication([])
    sentence = "The last train has already left, but if we follow the steps to the river we should still reach the old bridge before sunrise. We can meet the others at the tea house, just as we promised them last summer."
    for width, height in [(1843, 94), (920, 47)]:
        _font, lines = wrap_text(sentence, width, height)
        assert len(lines) == 2 and " ".join(lines) == sentence
    app.processEvents()
