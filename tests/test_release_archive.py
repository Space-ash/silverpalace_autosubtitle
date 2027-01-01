"""Regression checks for archive manifest restrictions before extraction."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "packaging"))
from release_archive import archive_index, inventory, safe_name


@pytest.mark.parametrize(
    "name",
    [
        "../other",
        "SPAS/../other",
        "/SPAS/file",
        "SPAS/C:stream",
        "SPAS/aux.txt",
        "SPAS/x. ",
        "SPAS//file",
        "SPAS/./file",
        "SPAS/COM¹.ini",
        "SPAS/x\nname",
    ],
)
def test_reject_invalid_archive_names(name):
    with pytest.raises(ValueError):
        safe_name(name)


@pytest.mark.parametrize(
    "listing",
    [
        "Path = SPAS/app.exe\nSize = 10\n\nPath = SPAS/APP.EXE\nSize = 10",
        "Path = SPAS/link\nSize = 0\nSymbolic Link = outside",
        "Path = SPAS/link\nSize = 0\nHard Link = outside",
        "Path = SPAS/link\nSize = 0\nAttributes = AL",
        "Path = SPAS/dir\nSize = 0\nFolder = +",
        "Path = outside\nSize = 11",
        "Path = SPAS\\..\\outside\nSize = 11",
    ],
)
def test_archive_index_rejects_unsafe_members(listing):
    with pytest.raises(ValueError):
        archive_index(listing)


def test_7z_index_and_expected_size_hash_manifest(tmp_path):
    folder = tmp_path / "SPAS"
    folder.mkdir()
    file = folder / "中文 名称.txt"
    file.write_bytes(b"fixture")
    entries = inventory(tmp_path, [file])
    assert archive_index("Path = SPAS\\中文 名称.txt\nSize = 7\nAttributes = A") == {
        "SPAS/中文 名称.txt": 7
    }
    assert entries["SPAS/中文 名称.txt"]["size"] == 7
    file.write_bytes(b"altered")
    assert inventory(tmp_path, [file]) != entries
