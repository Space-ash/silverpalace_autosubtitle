"""Build an isolated Windows release from the complete pending Git source."""

import argparse
import importlib.metadata
import json
import math
import os
import re
import runpy
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pefile
from audit_rc import candidate_files, verify_source_modules
from release_archive import digest, inventory, safe_name, sevenzip, verify_archive, write_inventory

ROOT = Path(__file__).resolve().parents[1]
MIB = 2**20
RUNTIME_NOTICES = (
    "numpy",
    "pillow",
    "psutil",
    "pywin32",
    "comtypes",
    "dxcam",
    "mss",
    "rapidfuzz",
    "onnxruntime",
    "opencv-python",
    "shapely",
    "pyclipper",
    "pyyaml",
    "six",
    "packaging",
    "flatbuffers",
    "protobuf",
    "colorama",
    "pyinstaller",
)
GENERATED = {
    "docs/phase-2-rc3-report.md",
    "docs/phase-2-rc4-report.md",
    "docs/phase-2-rc5-report.md",
    "docs/git-release-files.txt",
}


def run(*args, **kwargs):
    subprocess.run([str(arg) for arg in args], check=True, **kwargs)


def git_paths():
    data = subprocess.check_output(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"], cwd=ROOT
    )
    return sorted({safe_name(name) for name in data.decode().split("\0") if name})


def public_files(paths):
    errors, paths_out = [], []
    font_root = "src/spas/resources/fonts/"
    catalog = json.loads((ROOT / (font_root + "catalog.json")).read_text(encoding="utf-8"))
    binaries = {font_root + safe_name(item["file"]): item["sha256"] for item in catalog["fonts"]}
    if len(binaries) != 5 or not set(binaries) <= set(paths):
        raise ValueError("The five declared fonts must be present in the source snapshot")
    for item in catalog["fonts"]:
        font = ROOT / (font_root + item["file"])
        if (
            digest(font) != item["sha256"]
            or digest(font.with_name("OFL.txt")) != item["license_sha256"]
        ):
            raise ValueError(f"Built-in font or license hash changed: {item['file']}")
    secrets = re.compile(
        r"github_pat_[A-Za-z0-9_]{20,}|gh[pousr]_[A-Za-z0-9]{30,}|"
        r"-----BEGIN (?:RSA |OPENSSH |EC )?PRIVATE KEY-----|"
        r"(?i:[A-Z]:[/\\]+Users[/\\]+[A-Za-z0-9._-]+[/\\]+)"
    )
    for name in paths:
        path = ROOT / name
        if not path.is_file():
            continue
        if path.is_symlink() or path.resolve() != path.absolute():
            errors.append(name)
            continue
        if (
            name.startswith((".local/", ".venv/", "build/", "dist/"))
            or (path.suffix.lower() in {".ttf", ".otf", ".ttc"} and name not in binaries)
            or path.suffix.lower() in {".sqlite", ".sqlite3", ".db", ".exe", ".7z", ".zip", ".log"}
            or path.name
            in {
                "config.ini",
                "tutorial.ini",
                "tutorial.request",
                "application-updates.ini",
                "wiki-check.ini",
                "panel.lock",
                ".env",
            }
            or (path.name.startswith("commissions") and path.suffix.lower() == ".json")
        ):
            errors.append(name)
            continue
        if name not in binaries and path.suffix.lower() not in {".png", ".ico", ".isl"}:
            try:
                contents = path.read_text(encoding="utf-8-sig")
            except UnicodeError:
                errors.append(name)
                continue
            if secrets.search(contents):
                errors.append(name)
                continue
        paths_out.append(name)
    if errors:
        raise ValueError(f"Review these paths for private data, binaries or links: {errors}")
    return paths_out


def snapshot(destination, output_inventory):
    paths = public_files(git_paths())
    required = {
        "pyproject.toml",
        "uv.lock",
        "src/spas/app.py",
        "src/spas/application_updates.py",
        "src/spas/startup.py",
        "src/spas/tutorial.py",
        "src/spas/library_swap.py",
        "src/spas/resources/spas.ico",
        "src/spas/resources/config.default.ini",
        "packaging/SPAS.spec",
        "packaging/SPAS-Setup.iss",
    }
    if not required <= set(paths):
        raise ValueError(f"Missing release inputs: {required - set(paths)}")
    for name in paths:
        if name in GENERATED:
            continue
        out = destination / name
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / name, out)
    entries = inventory(destination, (p for p in destination.rglob("*") if p.is_file()))
    write_inventory(output_inventory, entries)
    print(
        f"Clean source snapshot: {len(entries)} files, manifest SHA256 {digest(output_inventory)}",
        flush=True,
    )


def collect_notices(source, bundle, seven, inno):
    folder = bundle / "LICENSES"
    shutil.copytree(source / "packaging" / "licenses", folder)
    shutil.copyfile(source / "THIRD-PARTY-NOTICES.md", bundle / "THIRD-PARTY-NOTICES.md")
    shutil.copyfile(Path(sys.base_prefix) / "LICENSE.txt", folder / "Python.txt")
    shutil.copyfile(inno.parent / "license.txt", folder / "Inno-Setup.txt")
    shutil.copyfile(seven.parents[1] / "License.txt", folder / "7-Zip.txt")
    for package in RUNTIME_NOTICES:
        distribution = importlib.metadata.distribution(package)
        notices = []
        for file in distribution.files:
            if any(part in file.name.lower() for part in ("license", "notice", "copying")):
                path = distribution.locate_file(file)
                if path.is_file():
                    content = path.read_text(encoding="utf-8", errors="replace")
                    if content not in {text for _, text in notices}:
                        notices.append((file.as_posix(), content))
        if not notices:
            raise ValueError(f"Missing wheel license text: {package}")
        (folder / f"wheel-{package}.txt").write_text(
            f"{package} {distribution.version}\n\n"
            + "\n\n".join(f"--- {name} ---\n{text}" for name, text in notices),
            encoding="utf-8",
        )


def release_names(release):
    tag = release["tag"]
    match = re.fullmatch(r"v(\d+\.\d+\.\d+)-rc\.(\d+)", tag)
    if not match or not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", release["repository"]):
        raise ValueError("Invalid release tag or GitHub repository")
    numbers, rc = match.groups()
    return (
        tag.removeprefix("v"),
        f"{numbers}.{rc}",
        f"{numbers}rc{rc}",
        f"SPAS-{tag}-windows-x64.7z",
        f"SPAS-Setup-{tag}-windows-x64",
    )


def check_tools(release, seven, inno):
    tools = release["tools"]
    if importlib.metadata.version("pyinstaller") != tools["pyinstaller"]:
        raise ValueError("PyInstaller does not match packaging/release.toml")
    if digest(seven) != tools["sevenzip_x64_sha256"]:
        raise ValueError("7-Zip executable does not match the pinned x64 tool")
    for name, checksum in tools["inno_files"].items():
        if digest(inno.parent / name) != checksum:
            raise ValueError(f"Inno Setup tool file does not match the lock: {name}")
    if inno.name.casefold() != "iscc.exe":
        raise ValueError("Pass the pinned ISCC.exe")


def build(seven, inno, work, output, extracted):
    release = tomllib.loads((ROOT / "packaging/release.toml").read_text(encoding="utf-8"))
    version, file_version, python_version, archive_name, installer_stem = release_names(release)
    check_tools(release, seven, inno)
    for path in (work, output, extracted):
        if path.exists() or any(parent.exists() and parent.is_symlink() for parent in path.parents):
            raise FileExistsError(f"Choose new release directories: {path}")
    work.mkdir(parents=True)
    output.mkdir(parents=True)
    source = work / "source"
    snapshot(source, work / "source-manifest.json")
    project = tomllib.loads((source / "pyproject.toml").read_text(encoding="utf-8"))
    if project["project"]["version"] != python_version:
        raise ValueError("Version in pyproject.toml does not match release.toml")
    metadata = runpy.run_path(str(source / "src/spas/__init__.py"))
    if (metadata["DISPLAY_VERSION"], metadata["__version__"], metadata["PROJECT_REPOSITORY"]) != (
        release["tag"],
        python_version,
        release["repository"],
    ):
        raise ValueError("Application version or update repository does not match release.toml")
    env = {
        **os.environ,
        "PYTHONPATH": str(source / "src"),
        "PYINSTALLER_CONFIG_DIR": str(work / "cache"),
    }
    run(
        sys.executable,
        "-m",
        "PyInstaller",
        "--distpath",
        output,
        "--workpath",
        work / "freeze",
        source / "packaging/SPAS.spec",
        cwd=source,
        env=env,
    )
    bundle = output / "SPAS"
    collect_notices(source, bundle, seven, inno)
    files = candidate_files(
        bundle, product_version=version, file_version=file_version, require_fonts=True
    )
    entries = inventory(output, files)
    write_inventory(work / "payload-manifest.json", entries)
    listfile = work / "archive-paths.txt"
    listfile.write_text("\n".join(entries) + "\n", encoding="utf-8")
    archive = output / archive_name
    sevenzip(
        seven,
        "a",
        "-t7z",
        "-mx=3",
        "-mmt=4",
        "-ms=off",
        "-scsUTF-8",
        archive,
        f"@{listfile}",
        cwd=output,
    )
    verify_archive(seven, archive, entries, extracted)
    modules = verify_source_modules(extracted / "SPAS/SPAS.exe", source)

    repo = f"https://github.com/{release['repository']}"
    packed, unpacked = archive.stat().st_size, sum(item["size"] for item in entries.values())
    defines = {
        "ReleaseTag": release["tag"],
        "ProjectURL": repo,
        "InstallerName": installer_stem,
        "FileVersion": file_version,
        "PayloadName": archive_name,
        "PayloadURL": f"{repo}/releases/download/{release['tag']}/{archive_name}",
        "PayloadSha": digest(archive),
        "PayloadBytes": packed,
        "DownloadMB": math.ceil(packed / MIB),
        "InstallMB": math.ceil(unpacked / MIB) + 64,
        "ExeSha": entries["SPAS/SPAS.exe"]["sha256"],
    }
    (work / "installer-inputs.json").write_text(json.dumps(defines, indent=2), encoding="ascii")
    run(
        inno,
        f"/O{output}",
        *(f"/D{key}={value}" for key, value in defines.items()),
        source / "packaging/SPAS-Setup.iss",
        cwd=source,
    )
    installer = output / (installer_stem + ".exe")
    pe = pefile.PE(str(installer))
    assert pe.OPTIONAL_HEADER.Subsystem == 2 and pe.OPTIONAL_HEADER.DATA_DIRECTORY[4].Size == 0
    with (output / "SHA256SUMS.txt").open("x", encoding="ascii") as stream:
        for item in (installer, archive):
            stream.write(f"{digest(item)}  {item.name}\n")
    results = {
        "installed_bytes": unpacked,
        "files": len(files),
        "package_bytes": packed,
        "installer_bytes": installer.stat().st_size,
        "installer_source": defines["PayloadURL"],
        "source_manifest_sha256": digest(work / "source-manifest.json"),
        "payload_manifest_sha256": digest(work / "payload-manifest.json"),
        "embedded_modules": modules,
    }
    (work / "release-metrics.json").write_text(json.dumps(results, indent=2), encoding="ascii")
    print(json.dumps(results))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sevenzip", required=True, type=Path)
    parser.add_argument("--iscc", required=True, type=Path)
    parser.add_argument("--work", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--extracted", required=True, type=Path)
    args = parser.parse_args()
    build(*(path.resolve() for path in vars(args).values()))
