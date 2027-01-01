from dataclasses import replace

import pytest
from PySide6.QtCore import QSettings

from spas.config import VERSION, Config, Preferences, bundled_defaults
from spas.geometry import Rect


def test_migrate_qsettings_player_and_round_trip_desktop_preferences(tmp_path):
    path = tmp_path / "config.ini"
    legacy = QSettings(str(path), QSettings.IniFormat)
    legacy.setValue("player/name", "小鱼, Nova @银")
    legacy.setValue("player/gender", "F")
    legacy.sync()
    del legacy

    config = Config(path)
    assert not config.notice and not config.error
    assert config.saved == replace(
        Preferences(), name="小鱼, Nova @银", gender="F", font="Segoe UI"
    )
    expected = replace(
        config.saved,
        process="Game.exe",
        backend="dxgi",
        predict=False,
        roi_width=74,
        roi_center=82.3,
        roi_height=12,
        width=700,
        height=460,
    )
    config.save(expected)
    saved = Config(path).saved
    assert saved == expected
    assert saved.crop(Rect(0, 0, 1000, 1000)) == Rect(130, 763, 740, 120)
    settings = QSettings(str(path), QSettings.IniFormat)
    assert settings.value("version", type=int) == VERSION
    assert not set(settings.allKeys()) & {"game/hwnd", "game/pid"}


def test_invalid_values_are_backed_up_with_valid_player_fields_retained(tmp_path):
    path = tmp_path / "config.ini"
    original = (
        f"[General]\nversion={VERSION}\n[capture]\nbackend=unknown\n"
        "[player]\nname=Nova\ngender=F\n[region]\nwidth=9999\ncenter=82\n"
        "[window]\nheight=-300\n[dialogue]\npredict=malformed\n"
    ).encode()
    path.write_bytes(original)
    config = Config(path)
    assert config.saved == replace(Preferences(), name="Nova", gender="F", roi_center=82)
    (backup,) = tmp_path.glob("config.invalid-*.ini")
    assert backup.read_bytes() == original and backup.name in config.notice
    assert Config(path).saved == config.saved and not Config(path).notice


def test_malformed_and_future_config_preserve_original(tmp_path):
    damaged = tmp_path / "broken.ini"
    raw = b"[player\nname=damaged\n\xff"
    damaged.write_bytes(raw)
    assert Config(damaged).saved == Preferences()
    assert next(tmp_path.glob("config.invalid-*.ini")).read_bytes() == raw
    assert damaged.read_bytes() != raw

    future = tmp_path / "future.ini"
    raw = f"[General]\nversion={VERSION + 1}\n[future]\nsetting=keep me\n".encode()
    future.write_bytes(raw)
    config = Config(future)
    config.save(replace(Preferences(), predict=False))
    assert config.read_only and config.notice and future.read_bytes() == raw


@pytest.mark.parametrize("width,center,height", [(50, 86.3, 8), (70, 86.0, 10)])
def test_v1_preserves_explicit_crop_and_unrecognized_settings(tmp_path, width, center, height):
    path = tmp_path / "config.ini"
    raw = (
        f"[General]\nversion=1\n[region]\nwidth={width}\ncenter={center}\nheight={height}\n"
        "[other]\nsetting=untouched\n"
    ).encode()
    path.write_bytes(raw)
    config = Config(path)
    assert bundled_defaults() == Preferences()
    assert (config.saved.roi_width, config.saved.roi_center, config.saved.roi_height) == (
        width,
        center,
        height,
    )
    assert config.saved.font == "Segoe UI" and config.saved.recognize_key == "Ctrl+Shift+R"
    assert next(tmp_path.glob("config.previous-*.ini")).read_bytes() == raw
    fields = ("roi_width", "roi_center", "roi_height")
    assert config.save(
        replace(config.saved, **{f: getattr(config.defaults, f) for f in fields}), clear=fields
    )
    saved = QSettings(str(path), QSettings.IniFormat)
    assert saved.value("other/setting") == "untouched"
    assert not any(key.startswith("region/") for key in saved.allKeys())


def test_import_checks_and_private_export(tmp_path):
    config = Config(tmp_path / "config.ini")
    private = replace(config.saved, name="Sample Name", process="game.exe", font="Arial")
    assert config.save(private)
    export = tmp_path / "spas-settings-test.ini"
    config.export(export, private)
    data = export.read_text()
    assert "Sample Name" not in data and "game.exe" not in data
    assert config.prepare_import(export, Preferences()).font == "Arial"
    export.write_text("[hotkeys]\npause=F7\nhide=F7\n")
    with pytest.raises(ValueError, match="重复"):
        config.prepare_import(export, private)
    assert Config(config.path).saved == private
