"""Audit a frozen candidate, then build its verified portable ZIP."""

import argparse
import hashlib
import json
from pathlib import Path
from types import CodeType
from zipfile import ZIP_DEFLATED, ZipFile

import pefile
from PyInstaller.archive.readers import CArchiveReader


def candidate_files(bundle, *, product_version, file_version, require_fonts=False):
    workspace = Path(__file__).resolve().parents[1]
    files = sorted(path for path in bundle.rglob("*") if path.is_file())
    relative = [path.relative_to(bundle) for path in files]
    forbidden_dirs = {".local", "backgrounds", "tests", "previews", "reports"}
    forbidden_names = {
        "config.ini",
        "wiki-check.ini",
        "wiki-check.pending",
        "dialogues.switch.ini",
        "dialogues.rollback-fixed.ini",
        "commissions_dialogues.json",
        "tutorial.ini",
        "tutorial.request",
        "application-updates.ini",
        "panel.lock",
    }
    for entry in relative:
        assert forbidden_dirs.isdisjoint(entry.parts), entry
        assert entry.name not in forbidden_names and not entry.name.startswith("config.previous-")
        assert entry.suffix.lower() not in {".db", ".sqlite", ".sqlite3", ".log"}
        assert (
            entry.suffix.lower() not in {".png", ".bmp", ".webp", ".jpg"}
            or entry.name == "spas.png"
        )

    if require_fonts:
        font_root = bundle / "_internal/spas/resources/fonts"
        fonts = json.loads((font_root / "catalog.json").read_text(encoding="utf-8"))["fonts"]
        expected_fonts = {font_root / font["file"] for font in fonts}
        actual_fonts = {path for path in files if path.suffix.lower() in {".ttf", ".otf", ".ttc"}}
        assert len(expected_fonts) == 5 and actual_fonts == expected_fonts
        for font in fonts:
            binary = font_root / font["file"]
            assert hashlib.sha256(binary.read_bytes()).hexdigest() == font["sha256"]
            assert (
                hashlib.sha256(binary.with_name("OFL.txt").read_bytes()).hexdigest()
                == font["license_sha256"]
            )

    exe = bundle / "SPAS.exe"
    pe = pefile.PE(str(exe))
    assert pe.FILE_HEADER.Machine == 0x8664 and pe.OPTIONAL_HEADER.Subsystem == 2
    assert {3, 14, 16} <= {entry.id for entry in pe.DIRECTORY_ENTRY_RESOURCE.entries}
    version = pe.FileInfo[0][0].StringTable[0].entries
    assert version[b"ProductVersion"] == product_version.encode("ascii")
    assert version[b"FileVersion"] == file_version.encode("ascii")
    major, minor, patch, build = map(int, file_version.split("."))
    fixed = pe.VS_FIXEDFILEINFO[0]
    assert fixed.FileVersionMS == fixed.ProductVersionMS == major << 16 | minor
    assert fixed.FileVersionLS == fixed.ProductVersionLS == patch << 16 | build
    archive = CArchiveReader(str(exe))
    pyz = archive.open_embedded_archive("PYZ.pyz")
    required = {"spas.app", "spas.desktop", "spas.wiki", "spas.timeline", "spas.self_check"}
    assert required <= pyz.toc.keys()
    private_paths = tuple(str(path).casefold().encode() for path in (workspace, Path.home()))
    for name in pyz.toc:
        if name == "spas" or name.startswith("spas."):
            code = pyz.extract(name, raw=True).lower().replace(b"/", b"\\")
            assert not any(mark in code for mark in private_paths), name
    assert "_internal" in {part for entry in relative for part in entry.parts}
    return files


def normalized_code(code):
    return code.replace(
        co_filename="",
        co_consts=tuple(
            normalized_code(item) if isinstance(item, CodeType) else item for item in code.co_consts
        ),
    )


def verify_source_modules(exe, source):
    pyz = CArchiveReader(str(exe)).open_embedded_archive("PYZ.pyz")
    modules = {name for name in pyz.toc if name == "spas" or name.startswith("spas.")}
    required = {
        "spas.application_updates",
        "spas.startup",
        "spas.tutorial",
        "spas.subtitle_fonts",
        "spas.self_check_update",
        "spas.library_update",
        "spas.library_swap",
    }
    assert required <= modules, required - modules
    for name in modules:
        path = (
            source
            / "src/spas"
            / ("__init__.py" if name == "spas" else name[5:].replace(".", "/") + ".py")
        )
        code = compile(path.read_bytes(), str(path), "exec", optimize=0)
        assert normalized_code(code) == normalized_code(pyz.extract(name)), name
    print(f"{len(modules)} embedded SPAS modules match the clean source snapshot", flush=True)
    return len(modules)


def zip_bundle(bundle, output, files):
    sums_path = output.with_name("SHA256SUMS.txt")
    if output.exists() or sums_path.exists():
        raise FileExistsError("Candidate ZIP or checksum file already exists")
    with ZipFile(output, "x", ZIP_DEFLATED, compresslevel=5) as package:
        for path in files:
            package.write(path, path.relative_to(bundle.parent).as_posix())
    with ZipFile(output) as package:
        assert package.testzip() is None
        names = package.namelist()
        assert len(names) == len({name.casefold() for name in names}) == len(files)
        assert set(names) == {path.relative_to(bundle.parent).as_posix() for path in files}
    sums = []
    for path in (output, bundle / "SPAS.exe"):
        with path.open("rb") as stream:
            name = path.relative_to(output.parent).as_posix()
            sums.append(f"{hashlib.file_digest(stream, 'sha256').hexdigest()}  {name}")
    with sums_path.open("x", encoding="ascii") as stream:
        stream.write("\n".join(sums) + "\n")
    print("\n".join(sums))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path)
    parser.add_argument("--product-version", required=True)
    parser.add_argument("--file-version", required=True)
    parser.add_argument("--zip", type=Path)
    args = parser.parse_args()
    entries = candidate_files(
        args.bundle, product_version=args.product_version, file_version=args.file_version
    )
    if args.zip:
        zip_bundle(args.bundle, args.zip, entries)
    print(f"Audited {len(entries)} files, Windows x64 GUI, icon and product version verified")
