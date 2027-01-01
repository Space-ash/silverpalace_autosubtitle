"""Write only bounded, allowlisted diagnostics to a user-selected JSON file."""

import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from . import DISPLAY_VERSION


def snapshot(latency):
    return {
        "version": DISPLAY_VERSION,
        "timings": latency.report(),
        "events": latency.timeline.snapshot() if latency.timeline else (),
    }


def export(path, latency):
    if path.suffix.casefold() != ".json":
        raise ValueError("诊断报告须使用 .json 扩展名。")
    with NamedTemporaryFile(dir=path.parent, suffix=".part", delete=False) as temp:
        temporary = Path(temp.name)
    try:
        temporary.write_text(
            json.dumps(snapshot(latency), ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
