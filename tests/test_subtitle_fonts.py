from dataclasses import replace

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QFontDatabase, QWheelEvent
from PySide6.QtWidgets import QApplication, QComboBox

from spas import app
from spas.config import Config
from spas.geometry import Rect
from spas.overlay import render_frame, subtitle_font
from spas.panel_widgets import Page
from spas.subtitle_fonts import EXPECTED_FAMILIES, FONT_ROOT, FontLibrary


@pytest.fixture
def qt():
    instance = QApplication.instance() or QApplication([])
    assert instance.platformName() == "offscreen"
    return instance


def synthetic_font(path, name="LabMono"):
    original = (FONT_ROOT / "cousine/Cousine-Bold.ttf").read_bytes()
    data = original.replace("Cousine".encode("utf-16-be"), name.encode("utf-16-be"))
    data = data.replace(b"Cousine", name.encode("ascii"))
    path.write_bytes(data)
    return data


def test_bundled_faces_and_same_named_application_font(qt, tmp_path):
    fonts = FontLibrary(tmp_path)
    box = Rect(0, 0, 900, 100)
    style = Config(tmp_path / "style.ini").saved.style
    assert tuple(fonts.builtins) == EXPECTED_FAMILIES and not fonts.missing
    before = render_frame(box, "The lantern is lit.", content_height=1440, style=style, fonts=fonts)
    collision = tmp_path / "替代同名字体.ttf"
    synthetic_font(collision, "Poppins")
    registration = QFontDatabase.addApplicationFont(str(collision))
    assert registration >= 0 and QFontDatabase.applicationFontFamilies(registration) == ["Poppins"]
    try:
        installed_face = subtitle_font("Poppins", fonts)
        assert installed_face.weight() == 600
        assert installed_face.fontTable("name") == fonts.builtins["Poppins"].raw.fontTable("name")
    finally:
        QFontDatabase.removeApplicationFont(registration)
    hashes = set()
    for family in fonts.builtins:
        image = render_frame(
            box,
            "The lantern is lit.",
            content_height=1440,
            style=replace(style, font=family),
            fonts=fonts,
        )
        assert any(image.constBits())
        hashes.add(bytes(image.constBits()))
    assert len(hashes) == 5 and bytes(before.constBits()) in hashes


def test_managed_font_import_reopen_remove_and_corruption(qt, tmp_path):
    source = tmp_path / "中文字体 文件.ttf"
    data = synthetic_font(source)
    fonts = FontLibrary(tmp_path)
    key = fonts.import_font(source)
    face = fonts.imported[key]
    assert face.family == "LabMono" and face.path.read_bytes() == data and face.path != source
    assert fonts.import_font(source) == key and len(fonts.imported) == 1
    with pytest.raises(ValueError, match="同名字族"):
        fonts.import_font(FONT_ROOT / "cousine/Cousine-Bold.ttf")
    bad = tmp_path / "损坏.ttf"
    bad.write_bytes(b"bad font")
    with pytest.raises(ValueError, match="TTF"):
        fonts.import_font(bad)
    fonts.close()
    restored = FontLibrary(tmp_path)
    assert restored.resolve(key)[0].family == "LabMono"
    restored.close()
    face.path.write_bytes(b"truncated")
    broken = FontLibrary(tmp_path)
    assert broken.unavailable == 1 and broken.resolve(key)[0].family == "Lato"
    assert broken.import_font(source) == key
    broken.remove(key)
    assert source.read_bytes() == data and not face.path.exists()


def test_imported_font_selection_is_a_draft_and_safe_removal(qt, tmp_path, monkeypatch):
    panel = app.Panel(Config(tmp_path / "config.ini"), enable_tray=False)
    source = tmp_path / "用户 字体.ttf"
    synthetic_font(source)
    monkeypatch.setattr("spas.appearance.QFileDialog.getOpenFileName", lambda *_: (str(source), ""))
    monkeypatch.setattr("spas.appearance.QMessageBox.question", lambda *_: app.QMessageBox.Yes)
    try:
        page = panel.appearance
        page.import_font()
        key = page.draft.font
        assert key.startswith("user:") and panel.preferences.font == "Lato"
        page.discard()
        assert page.draft.font == "Lato" and key in panel.fonts.imported
        page.import_font()
        page.save()
        assert Config(panel.config.path).saved.font == key
        export = tmp_path / "export.ini"
        panel.config.export(export, panel.preferences)
        assert key not in export.read_text(encoding="utf-8")
        page.edit("size", 44)
        assert page.remove_font(key)
        assert panel.preferences.font == "Lato" and panel.preferences.size != 44
        assert page.draft.size == 44 and source.is_file()
    finally:
        panel.exit_program()
        qt.processEvents()


def send_wheel(widget, direction, *, pixel):
    pos = QPointF(widget.rect().center())
    event = QWheelEvent(
        pos,
        QPointF(widget.mapToGlobal(pos.toPoint())),
        QPoint(0, 32 * direction) if pixel else QPoint(),
        QPoint() if pixel else QPoint(0, 120 * direction),
        Qt.NoButton,
        Qt.NoModifier,
        Qt.ScrollUpdate,
        False,
    )
    QApplication.sendEvent(widget, event)


def test_appearance_wheels_scroll_without_changes(qt, tmp_path, monkeypatch):
    monkeypatch.setattr(app.QMessageBox, "warning", lambda *_: app.QMessageBox.Yes)
    panel = app.Panel(Config(tmp_path / "config.ini"), enable_tray=False)
    panel.resize(560, 380)
    panel.show()
    panel.go(Page.APPEARANCE)
    page = panel.appearance
    page.unlock()
    qt.processEvents()
    try:
        bar = page.scroll.verticalScrollBar()
        assert bar.maximum() > 64
        controls = [page.aspect, page.zoom, page.long, *page.controls.values()]
        draft, saved = page.draft, panel.config.path.read_bytes()
        enabled, aspect = page.save_button.isEnabled(), page.aspect.currentIndex()
        for widget in controls:
            line_edit = getattr(widget, "lineEdit", lambda: None)()
            for target in (widget, line_edit) if line_edit is not None else (widget,):
                for pixel in (False, True):
                    for direction in (-1, 1):
                        for focused in (False, True):
                            (target if focused else page.save_button).setFocus()
                            bar.setValue(bar.maximum() // 2)
                            previous = bar.value()
                            send_wheel(target, direction, pixel=pixel)
                            assert (previous - bar.value()) * direction > 0
                            bar.setValue(0 if direction == 1 else bar.maximum())
                            previous = bar.value()
                            send_wheel(target, direction, pixel=pixel)
                            assert bar.value() == previous
        assert page.draft == draft and panel.config.path.read_bytes() == saved
        assert page.save_button.isEnabled() == enabled and page.aspect.currentIndex() == aspect
        assert not page.zoom.isChecked() and not page.long.isChecked()
        assert isinstance(page.controls["font"], QComboBox)
        assert (
            page.controls["color"].icon().pixmap(18, 18).toImage().pixelColor(8, 8).name()
            == "#ffffff"
        )
        assert (
            page.controls["stroke_color"].icon().pixmap(18, 18).toImage().pixelColor(8, 8).name()
            == "#000000"
        )
    finally:
        panel.exit_program()
        qt.processEvents()
