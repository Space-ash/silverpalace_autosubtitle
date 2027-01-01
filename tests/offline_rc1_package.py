"""Read-only candidate verification; only the designated QA temp tree is written."""

import argparse
import hashlib
import os
import stat
from pathlib import Path, PurePosixPath
from types import CodeType
from zipfile import ZipFile

import pefile
from PyInstaller.archive.readers import CArchiveReader

ROOT = Path(__file__).resolve().parents[1]
EXE = "SPAS/SPAS.exe"


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def normalized(code):
    return code.replace(
        co_filename="",
        co_consts=tuple(
            normalized(item) if isinstance(item, CodeType) else item for item in code.co_consts
        ),
    )


def compare_embedded_modules(exe):
    archive = CArchiveReader(str(exe)).open_embedded_archive("PYZ.pyz")
    matched, unmatched = [], []
    for name in sorted(archive.toc):
        if name != "spas" and not name.startswith("spas."):
            continue
        relative = "__init__.py" if name == "spas" else name[5:].replace(".", "/") + ".py"
        path = ROOT / "src" / "spas" / relative
        if path.is_file() and normalized(archive.extract(name)) == normalized(
            compile(path.read_bytes(), str(path), "exec", optimize=0)
        ):
            matched.append(name)
        else:
            unmatched.append(name)
    print(f"{len(matched)} embedded SPAS modules match the workspace: {', '.join(matched)}")
    assert not unmatched, unmatched


def main(candidate, product_version, file_version, files):
    group = Path(os.environ["SPAS_QA_GROUP"]).resolve(strict=True)
    assert (group.parent / ".spas-offline-qa").is_file()
    assert Path(os.environ["LOCALAPPDATA"]).resolve() == group / "local"
    extracted = group / "候选包 解压"
    assert not extracted.exists()
    zip_name = f"SPAS-v{product_version}-windows-x64.zip"

    sums = {}
    for line in (candidate / "SHA256SUMS.txt").read_text(encoding="ascii").splitlines():
        checksum, name = line.split("  ", 1)
        assert name not in sums
        sums[name] = checksum
    assert set(sums) == {zip_name, EXE}
    for name, expected in sums.items():
        actual = digest(candidate / name)
        assert actual == expected, name
        print(f"{actual}  {name}", flush=True)

    expected = {
        path.relative_to(candidate).as_posix()
        for path in (candidate / "SPAS").rglob("*")
        if path.is_file()
    }
    with ZipFile(candidate / zip_name) as package:
        paths = package.namelist()
        assert len(paths) == len(set(paths)) == len({name.casefold() for name in paths})
        assert len(paths) == len(expected) == files
        assert set(paths) == expected
        for entry in package.infolist():
            path = PurePosixPath(entry.filename)
            assert path.parts[0] == "SPAS" and not path.is_absolute() and ".." not in path.parts
            assert not any(":" in part or "\\" in part for part in path.parts)
            assert not entry.is_dir() and not stat.S_ISLNK(entry.external_attr >> 16)
        assert package.testzip() is None
        package.extractall(extracted)

    actual = {
        path.relative_to(extracted).as_posix() for path in extracted.rglob("*") if path.is_file()
    }
    assert actual == expected
    for name in sorted(expected):
        assert digest(extracted / name) == digest(candidate / name), name
    print(f"{len(expected)} paths, CRC and extracted SHA-256 match", flush=True)
    pe = pefile.PE(str(extracted / EXE))
    version = pe.FileInfo[0][0].StringTable[0].entries
    assert version[b"ProductVersion"] == product_version.encode("ascii")
    assert version[b"FileVersion"] == file_version.encode("ascii")
    compare_embedded_modules(extracted / EXE)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("--product-version", required=True)
    parser.add_argument("--file-version", required=True)
    parser.add_argument("--files", type=int, required=True)
    args = parser.parse_args()
    main(args.candidate, args.product_version, args.file_version, args.files)
