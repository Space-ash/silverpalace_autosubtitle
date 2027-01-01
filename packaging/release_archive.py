"""Create reproducible inventories and verify a 7z before and after extraction."""

import hashlib
import json
import subprocess
from pathlib import PurePosixPath

DOS_NAMES = {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"} | {
    f"{kind}{digit}" for kind in ("COM", "LPT") for digit in "123456789¹²³"
}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def safe_name(name):
    path = PurePosixPath(name)
    if (
        not name
        or path.is_absolute()
        or str(path) != name
        or not all(
            part not in (".", "..")
            and not part.endswith((" ", "."))
            and not any(c in '<>:"\\|?*' or ord(c) < 32 for c in part)
            and part.split(".")[0].upper() not in DOS_NAMES
            for part in path.parts
        )
    ):
        raise ValueError(f"Unexpected archive path: {name!r}")
    return name


def inventory(root, files):
    entries, folded = {}, set()
    for path in sorted(files):
        name = safe_name(path.relative_to(root).as_posix())
        if name.casefold() in folded or path.is_symlink() or path.resolve() != path.absolute():
            raise ValueError(f"Duplicate or linked path: {name}")
        entries[name] = {"size": path.stat().st_size, "sha256": digest(path)}
        folded.add(name.casefold())
    return entries


def write_inventory(output, entries):
    with output.open("x", encoding="utf-8") as stream:
        json.dump(entries, stream, ensure_ascii=False, sort_keys=True, indent=2)
        stream.write("\n")


def sevenzip(tool, *args, cwd=None):
    return subprocess.run(
        [str(tool), *map(str, args), "-sccUTF-8"],
        cwd=cwd,
        check=True,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        encoding="utf-8",
        errors="replace",
    ).stdout


def archive_index(listing):
    entries, folded = {}, set()
    for block in listing.strip().split("\n\n"):
        fields = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
        name = safe_name(fields["Path"].replace("\\", "/"))
        attributes = fields.get("Attributes", "").split()
        if (
            not name.startswith("SPAS/")
            or fields.get("Folder") == "+"
            or any(
                fields.get(key)
                for key in ("Symbolic Link", "Hard Link", "Reparse Point", "Alternate Stream")
            )
            or (attributes and any(flag in attributes[0] for flag in "DL"))
            or name.casefold() in folded
        ):
            raise ValueError(f"Archive contains an unexpected directory, link or duplicate: {name}")
        entries[name] = int(fields["Size"])
        folded.add(name.casefold())
    return entries


def verify_archive(tool, archive, expected, destination):
    observed = archive_index(sevenzip(tool, "l", "-ba", "-slt", archive))
    if observed != {name: entry["size"] for name, entry in expected.items()}:
        raise ValueError("7z paths or sizes do not match the clean build")
    crc = sevenzip(tool, "t", archive)
    if "Everything is Ok" not in crc:
        raise ValueError("7z integrity test did not confirm the archive")
    destination.mkdir()
    sevenzip(tool, "x", "-y", f"-o{destination}", archive)
    actual = inventory(destination, (p for p in destination.rglob("*") if p.is_file()))
    if actual != expected:
        raise ValueError("Extracted files do not match the clean build")
    print(f"7z CRC, {len(actual)} paths, sizes and SHA256 hashes verified", flush=True)
