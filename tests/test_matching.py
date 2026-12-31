import pytest
from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from spas.controls import Calibration
from spas.dialogue_tracker import Context
from spas.matcher import Matcher
from spas.model import Line, Position, normalize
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


@pytest.mark.parametrize(
    ("name", "speaker"), [("小鱼", "小鱼・侦探："), ("Alex Roe", "Detective： ALEX·ROE")]
)
def test_player_speaker_aliases_across_exact_ambiguity_and_branch(name, speaker):
    zh = "先把信放在门口吧。"
    player = Line(
        "1",
        zh,
        "Leave the letter there, Detective.",
        "{PlayerName}·侦探",
        position=Position("1", "2", "1/0/0"),
        speaker_id="1",
    )
    other = Line("2", zh, "Please set the letter outside.", "小禾", speaker_id="20")
    matcher = Matcher(Catalog(player, other), name)
    assert matcher.resolve(zh, 0.99).ambiguous
    assert matcher.resolve(zh, 0.99, speaker).line == player
    assert matcher.resolve(zh, 0.99, "小禾:").line == other
    context = Context(("1", "2"), (player,))
    hit = matcher.resolve(zh, 0.99, speaker, story=context)
    assert hit.position == player.position and "分支首句" in hit.reason
    assert matcher.resolve(zh, 0.99, "小禾", story=context).line == other
    assert Matcher(Catalog(player)).resolve(zh, 0.99, name).line == player
    assert Matcher(Catalog(player, other)).resolve(zh, 0.99, name).line is None


def test_fixed_body_template_only_accepts_configured_name_and_fixed_text():
    row = Line("3", "{PlayerName}，请把那封信放在桌子上。", "Detective {PlayerName}, put it down.")
    book = Catalog(row)
    matcher = Matcher(book, "Alex Roe")
    hit = matcher.resolve("ALEX・ROE：请把那封信放在桌子上", 0.98)
    assert hit.score == 100 and hit.line.zh.startswith("Alex Roe")
    assert hit.line.en.startswith("Detective Alex Roe")
    for text, confidence in [
        ("ALEX・ROE：请把那封信放在桌子上", 0.93),
        ("Sam Roe：请把那封信放在桌子上", 0.99),
        ("ALEX・ROE：请把那封信放在桌子", 0.99),
    ]:
        assert matcher.resolve(text, confidence).line is None
    assert Matcher(book).resolve("Alex Roe：请把那封信放在桌子上", 0.99).line is None


def test_local_player_settings_round_trip(tmp_path):
    qt = QApplication.instance() or QApplication([])
    path = str(tmp_path / "profile.ini")
    calibration = Calibration(QSettings(path, QSettings.IniFormat))
    calibration.player.setText("小鱼 Nova")
    calibration.gender.setCurrentIndex(2)
    reopened = Calibration(QSettings(path, QSettings.IniFormat))
    assert reopened.player.text() == "小鱼 Nova" and reopened.gender.currentIndex() == 2
    qt.processEvents()


def test_long_english():
    app = QApplication.instance() or QApplication([])
    sentence = "The last train has already left, but if we follow the steps to the river we should still reach the old bridge before sunrise. We can meet the others at the tea house, just as we promised them last summer."
    for width, height in [(1843, 94), (920, 47)]:
        _font, lines = wrap_text(sentence, width, height)
        assert len(lines) == 2 and " ".join(lines) == sentence
    app.processEvents()
