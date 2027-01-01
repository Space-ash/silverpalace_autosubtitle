"""Compare clean processes at rest using equivalent 2B and RC panel states."""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

SCENARIOS = ("idle", "home", "background", "tray", "diagnostics")


def sample(scenario, seconds, baseline):
    import psutil
    from PIL import Image, ImageDraw
    from PySide6.QtCore import QEventLoop, QTimer
    from PySide6.QtGui import QFontDatabase
    from PySide6.QtWidgets import QApplication

    from spas import app
    from spas.config import Config

    qt = QApplication([])
    qt.setQuitOnLastWindowClosed(False)
    fonts = Path(os.environ["SystemRoot"]) / "Fonts"
    for name in ("msyh.ttc", "msyhbd.ttc", "segoeui.ttf"):
        if (fonts / name).is_file():
            QFontDatabase.addApplicationFont(str(fonts / name))
    app.list_windows = list
    with TemporaryDirectory(prefix="SPAS benchmark ") as root:
        os.environ["LOCALAPPDATA"] = root
        panel = (
            app.Panel(Config())
            if baseline
            else app.Panel(Config(), diagnostics=scenario == "diagnostics", enable_tray=False)
        )
        panel.resize(920, 700)
        if scenario in ("home", "background", "diagnostics"):
            panel.show()
        if scenario == "background" and not baseline:
            from spas.panel_theme import read_background, save_background

            src = Path(root) / "synthetic.webp"
            image = Image.new("RGB", (1920, 1080), "#b3c9e9")
            draw = ImageDraw.Draw(image)
            draw.ellipse((360, 80, 1900, 1360), fill="#243b5c")
            image.save(src)
            asset = save_background(panel.config.path.parent, read_background(src))
            panel.save_panel_preferences(background_asset=asset.name)
        if scenario == "tray" and not baseline:
            panel.in_tray = True
            panel.check_tray = lambda: None
            panel.ui_timer.start(1400)
        if scenario == "diagnostics":
            if baseline:
                next(b for b in panel.nav.buttons() if b.text() == "高级与诊断").click()
            else:
                from spas.panel_widgets import Page

                panel.go(Page.DIAGNOSTICS)
            panel.tabs.setCurrentWidget(panel.latency_view)
        loop = QEventLoop()
        QTimer.singleShot(500, loop.quit)
        loop.exec()
        process = psutil.Process()
        cpu = process.cpu_times()
        start = perf_counter()
        QTimer.singleShot(round(seconds * 1000), loop.quit)
        loop.exec()
        end = perf_counter()
        after = process.cpu_times()
        stats = {
            "scenario": scenario,
            "cpu_percent_one_core": round(
                100 * (after.user + after.system - cpu.user - cpu.system) / (end - start), 2
            ),
            "rss_mib": round(process.memory_info().rss / 2**20, 1),
            "threads": process.num_threads(),
            "handles": process.num_handles(),
        }
        if baseline:
            panel.close()
        else:
            panel.exit_program()
        return stats


def compare(baseline, seconds):
    current = Path(__file__).resolve().parents[1] / "src"
    for scenario in SCENARIOS:
        for name, folder in (("2B", baseline), ("RC", current)):
            env = {**os.environ, "QT_QPA_PLATFORM": "offscreen", "PYTHONPATH": str(folder)}
            output = subprocess.check_output(
                [
                    sys.executable,
                    __file__,
                    "--child",
                    scenario,
                    "--seconds",
                    str(seconds),
                    "--flavor",
                    name,
                ],
                env=env,
            )
            print(name, output.decode().strip(), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--seconds", type=float, default=4)
    parser.add_argument("--child", choices=SCENARIOS)
    parser.add_argument("--flavor", choices=("2B", "RC"))
    args = parser.parse_args()
    if args.child:
        print(json.dumps(sample(args.child, args.seconds, args.flavor == "2B")))
    elif args.baseline:
        compare(args.baseline.resolve(), args.seconds)
    else:
        parser.error("--baseline is required")
