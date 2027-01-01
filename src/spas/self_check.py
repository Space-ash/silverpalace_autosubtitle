"""No-window smoke test for the frozen application and its packaged resources."""

import json
import os
import socket
import ssl
import sys
import traceback
from dataclasses import replace
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory, gettempdir


def check(mode):
    import cv2
    import dxcam
    import mss
    import numpy as np
    import onnxruntime
    import windows_capture
    from PIL import Image
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication

    from . import DISPLAY_VERSION, app
    from .config import RESOURCES, Config, Preferences, bundled_defaults
    from .database import default_path
    from .desktop import Instance
    from .geometry import Rect
    from .ocr import recognize, sample_image
    from .overlay import render_frame, subtitle_font, wrap_text
    from .panel_theme import THEMES, read_background, save_background
    from .panel_widgets import Page
    from .shortcuts import Action
    from .subtitle_fonts import EXPECTED_FAMILIES, REQUIRED_GLYPHS
    from .tutorial import Tutorial
    from .window_icon import ICON_SIZES, app_icon, set_app_id

    assert sys.maxsize > 2**32
    assert set_app_id() == 0
    qt = QApplication(["SPAS"])
    assert qt.platformName() == ("windows" if mode == "native" else "offscreen")
    assert qt.platformName() and QIcon(str(RESOURCES / "spas.ico")).pixmap(32).size().width() == 32
    assert all(not app_icon().pixmap(size).isNull() for size in ICON_SIZES)
    with Image.open(RESOURCES / "spas.ico") as icon:
        assert icon.ico.sizes() == {(size, size) for size in (16, 20, 24, 32, 48, 64, 128, 256)}
    with Image.open(RESOURCES / "spas.png") as master:
        assert master.mode == "RGBA" and master.width == master.height
    assert bundled_defaults() == Preferences()

    data = default_path().parent
    old = (
        b"[General]\nversion=2\n[region]\nwidth=50\ncenter=86.3\nheight=8\n"
        b"[style]\nfont=Arial\n[hotkeys]\npause=F7\n[player]\nname=Fixture\n"
    )
    if mode == "migrate":
        data.mkdir(parents=True, exist_ok=True)
        path = data / "config.ini"
        assert not path.exists()
        path.write_bytes(old)
    config = Config()
    assert config.path.is_file() and not config.error
    first = Instance(data, lambda: None)
    second = Instance(data, lambda: None)
    try:
        assert first.open() and not second.open()
        qt.processEvents()
    finally:
        second.close()
        first.close()
    if mode in ("migrate", "reopen"):
        assert config.saved.roi_width == 50 and config.saved.roi_center == 86.3
        assert config.saved.font == "Arial" and config.saved.pause_key == "F7"
        assert config.saved.name == "Fixture"
        (backup,) = data.glob("config.previous-*.ini")
        assert backup.read_bytes() == old
    else:
        assert config.saved == Preferences()
    if mode == "reopen":
        assert config.saved.theme == "pine" and config.saved.background_asset
    if mode == "migrate":
        with TemporaryDirectory() as folder:
            source = Path(folder) / "背景 实例.webp"
            Image.new("RGB", (160, 90), "#315fca").save(source)
            asset = save_background(data, read_background(source))
        assert config.save(replace(config.saved, theme="pine", background_asset=asset.name))
    discover = app.list_windows
    app.list_windows = list
    font_results = {}
    try:
        panel = app.Panel(config, diagnostics=mode == "diagnostics", enable_tray=False)
        try:
            assert not panel.isVisible()
            assert not panel.service.has_library and not panel.service.path.exists()
            assert (Page.DIAGNOSTICS in panel.page_widgets) == (mode == "diagnostics")
            assert hasattr(panel, "frame_preview") == (mode == "diagnostics")
            assert panel.property("theme") in THEMES
            if mode == "fresh":
                assert panel.tutorial_state.should_offer(existing=False)
                tutorial = Tutorial(panel, panel.tutorial_state)
                assert not tutorial.isVisible() and tutorial.step == 0
                assert tutorial.pages.count() == 4
                tutorial.navigate(1)
                assert tutorial.step == 1 and not panel.service.updater.job
                tutorial.navigate(1)
                tutorial.navigate(1)
                assert (
                    tutorial.step == 3
                    and "Ctrl+Shift+P" in tutorial.key_labels[Action.PAUSE].text()
                )
                tutorial.reject()
                from .appearance import SHORT_EN

                assert tuple(panel.fonts.builtins) == EXPECTED_FAMILIES and not panel.fonts.missing
                for name, face in panel.fonts.builtins.items():
                    raw = subtitle_font(name, panel.fonts)
                    assert raw.familyName() == face.raw.familyName()
                    assert all(raw.glyphIndexesForString(REQUIRED_GLYPHS))
                    style = replace(config.saved.style, font=name)
                    panel.appearance.edit("font", name)
                    scene = panel.appearance.scene
                    scene.resize(520, 265)
                    scene.grab()
                    client = panel.appearance.client()
                    box = panel.appearance.draft.safe_english(client)
                    expected = render_frame(
                        box, SHORT_EN, style=style, content_height=client.h, fonts=panel.fonts
                    )
                    assert scene.bitmap == expected and any(expected.constBits())
                    assert len(wrap_text("Hello!", 300, 85, raw, 32, 1)) == 1
                    assert (
                        len(wrap_text("Hello, friend! Take the lantern.", 350, 94, raw, 34, 2)) == 2
                    )
                    font_results[name] = {
                        "face": raw.familyName(),
                        "weight": raw.weight(),
                        "preinstalled": name.casefold() in panel.fonts.system,
                    }
            if mode == "migrate":
                saved_style = Config(data / "verify-font.ini")
                assert saved_style.save(replace(saved_style.saved, font="Poppins"))
            if mode == "reopen":
                saved_style = Config(data / "verify-font.ini")
                assert saved_style.saved.font == "Poppins"
                assert subtitle_font(saved_style.saved.font, panel.fonts).familyName() == "Poppins"
            if mode in ("migrate", "reopen"):
                assert not panel.backdrop.image.isNull()
                assert not panel.tutorial_state.should_offer(existing=True)
            if mode == "native":
                import win32gui

                hwnd = int(panel.winId())
                assert win32gui.GetParent(hwnd) == 0
                native_before = list(map(bool, panel.native_icon.handles(hwnd)))
                assert panel.sync_native_icon()
                native_after = list(map(bool, panel.native_icon.handles(hwnd)))
                assert native_after[:2] == [True, True]
                icons = panel.native_icon.icons
                for _ in range(4):
                    assert panel.sync_native_icon() and panel.native_icon.icons == icons
                panel.destroy()
                assert panel.sync_native_icon()
                assert panel.native_icon.handles(int(panel.winId()))[:2] == panel.native_icon.icons
        finally:
            panel.close()
    finally:
        app.list_windows = discover
    sample = sample_image()
    still_formats = []
    with TemporaryDirectory(prefix="SPAS 单图 ") as temp:
        path = Path(temp) / "字幕 样图.png"
        ok, encoded = cv2.imencode(".png", sample)
        assert ok
        path.write_bytes(encoded.tobytes())
        text, score = recognize(path)
        assert text == "今晚的月亮很美" and score >= 0.90
        if mode == "diagnostics":
            for suffix in ("png", "jpeg", "webp"):
                background = Path(temp) / f"中文 背景.{suffix}"
                Image.new("RGB", (160, 90), "#315fca").save(background)
                with Image.open(BytesIO(read_background(background))) as decoded:
                    assert decoded.size == (160, 90) and decoded.format == "JPEG"
                still_formats.append(suffix)
    assert not render_frame(
        Rect(0, 0, 896, 70), "The lantern is lit.", content_height=1080
    ).isNull()
    assert cv2.countNonZero(np.ones((8, 8), np.uint8)) == 64
    assert callable(windows_capture.WindowsCapture) and callable(mss.MSS)
    assert "CPUExecutionProvider" in onnxruntime.get_available_providers()
    assert ssl.create_default_context().cert_store_stats()["x509_ca"] > 0
    dxcam.device_info()
    qt.quit()
    result = {
        "ok": True,
        "mode": mode,
        "frozen": bool(getattr(sys, "frozen", False)),
        "qt": qt.platformName(),
        "version": DISPLAY_VERSION,
        "offline_ocr_confidence": round(score, 3),
        "backends_loaded": ["WGC", "DXGI", "BitBlt"],
        "no_dialogue_library": True,
        "tls_certificates": True,
    }
    if mode == "native":
        result["window_icons_before"] = native_before
        result["window_icons_after"] = native_after
    if still_formats:
        result["background_formats"] = still_formats
    if font_results:
        result["built_in_fonts"] = font_results
    return result


def run(args):
    if len(args) != 3 or args[1] not in (
        "fresh",
        "migrate",
        "reopen",
        "diagnostics",
        "native",
        "updates",
    ):
        return 2
    if args[1] == "updates":
        return run_updates(args[0], args[2])
    report, mode, data = Path(args[0]).resolve(), args[1], Path(args[2]).resolve()
    if data == Path(os.environ["LOCALAPPDATA"]).resolve():
        return 2
    if data.exists() and mode != "reopen":
        return 2
    marker = data / ".spas-self-check"
    if mode == "reopen" and not marker.is_file():
        return 2
    os.environ["LOCALAPPDATA"] = str(data)
    os.environ["QT_QPA_PLATFORM"] = "windows" if mode == "native" else "offscreen"

    def reject_connection(*_args, **_kwargs):
        raise RuntimeError("Network disabled in self-check")

    socket.socket.connect = socket.socket.connect_ex = reject_connection
    try:
        result = check(mode)
        if mode == "migrate":
            marker.touch()
    except Exception:  # noqa: BLE001 - preserve bootstrap errors for a console-free EXE
        result = {"ok": False, "mode": mode, "error": traceback.format_exc()}
    report.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    return int(not result["ok"])


def run_updates(output, fixture):
    temp = Path(gettempdir()).resolve()
    report = Path(output).resolve()
    if (
        fixture != "synthetic"
        or report.name != "updates.json"
        or report.parent.parent != temp
        or not report.parent.name.startswith("SPAS 打包自检 ")
        or not report.parent.is_dir()
    ):
        return 2

    def reject_connection(*_args, **_kwargs):
        raise RuntimeError("Network disabled in self-check")

    socket.getaddrinfo = socket.socket.connect = socket.socket.connect_ex = reject_connection
    try:
        stream = report.open("x", encoding="utf-8")
    except OSError:
        return 2
    with stream, TemporaryDirectory(prefix="SPAS 更新自检 ", dir=temp) as scratch:
        os.environ["LOCALAPPDATA"] = scratch
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
        try:
            from .self_check_update import run

            result = run(Path(scratch), frozen=bool(getattr(sys, "frozen", False)))
        except Exception:  # noqa: BLE001 - report frozen startup failures
            result = {"ok": False, "mode": "updates", "error": traceback.format_exc()}
        json.dump(result, stream, ensure_ascii=False, indent=2)
    return int(not result["ok"])
