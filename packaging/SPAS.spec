# -*- mode: python ; coding: utf-8 -*-

from pathlib import Path
import json

from PyInstaller.utils.hooks import collect_data_files, collect_dynamic_libs

root = Path(SPECPATH).parent
resources = root / "src" / "spas" / "resources"
font_root = resources / "fonts"
fonts = json.loads((font_root / "catalog.json").read_text(encoding="utf-8"))["fonts"]
font_files = [font_root / "catalog.json"]
for item in fonts:
    binary = font_root / item["file"]
    font_files.extend((binary, binary.with_name("OFL.txt")))

a = Analysis(
    [str(root / "src" / "spas" / "__main__.py")],
    pathex=[str(root / "src")],
    binaries=collect_dynamic_libs("onnxruntime"),
    datas=[
        (str(resources / name), "spas/resources")
        for name in ("config.default.ini", "spas.ico", "spas.png")
    ] + [(str(file), (Path("spas/resources") / file.parent.relative_to(resources)).as_posix())
         for file in font_files]
      + collect_data_files("rapidocr_onnxruntime", includes=["config.yaml", "models/*.onnx"]),
    hiddenimports=["onnxruntime.capi.onnxruntime_pybind11_state", "rapidfuzz.fuzz_cpp"],
    excludes=["tkinter"],
)

# SPAS decodes still images and captures in-memory frames. Neither optional codec
# is used by the supported image inputs (PNG, JPEG, BMP and WebP).
unused_codecs = {
    "cv2/opencv_videoio_ffmpeg510_64.dll",
    "pil/_avif.cp312-win_amd64.pyd",
}
matched = {
    name.replace("\\", "/").casefold()
    for name, _, _ in a.binaries
    if name.replace("\\", "/").casefold() in unused_codecs
}
if matched != unused_codecs:
    raise ValueError(f"Recheck frozen codec exclusions after dependency changes: {sorted(matched)}")
a.binaries = [
    entry for entry in a.binaries if entry[0].replace("\\", "/").casefold() not in unused_codecs
]
print(f"Excluded optional codecs: {', '.join(sorted(matched))}")

pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SPAS",
    console=False,
    icon=str(resources / "spas.ico"),
    version=str(root / "packaging" / "windows_version.txt"),
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="SPAS")
