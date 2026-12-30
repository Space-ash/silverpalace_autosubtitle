"""Interactive native integration probe. Only the spawned fixture may be sampled."""

import argparse
import subprocess
import time
import zlib

import mss
import numpy as np
import win32gui as gui
import win32process
from PySide6.QtWidgets import QApplication

from spas.capture import BACKENDS, DXGI
from spas.game import foreground
from spas.overlay import Overlay, test_sentence
from spas.worker import Session, Worker


def pump(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)


def probe(mode):
    app = QApplication.instance() or QApplication([])
    app.setQuitOnLastWindowClosed(False)
    overlay = Overlay()
    worker = Worker()
    worker.start()
    child = subprocess.Popen([".local/target.exe", mode])
    hwnd = None
    try:
        for _ in range(700):
            found = gui.FindWindow("SPAS_DXGI_TEST", None)
            if found and win32process.GetWindowThreadProcessId(found)[1] == child.pid:
                hwnd = found
                if "FSE=" in gui.GetWindowText(hwnd) and gui.GetForegroundWindow() == hwnd:
                    break
            if child.poll() is not None:
                raise RuntimeError(f"fixture failed: {child.returncode}")
            pump(0.05)
        pump(0.45)
        identity = (hwnd, child.pid)
        target = foreground(identity)
        if not target:
            raise RuntimeError("fixture is not in foreground")
        state = gui.GetWindowText(hwnd)
        print(mode, state, target.client, target.dpi, target.device, flush=True)
        if (mode == "exclusive") != state.endswith("=1"):
            raise RuntimeError("unexpected DXGI fullscreen state")

        def focused():
            if foreground(identity) != target or gui.GetWindowText(hwnd) != state:
                raise RuntimeError("foreground, geometry or fullscreen status changed")

        def show(count):
            focused()
            assert overlay.display(target, test_sentence(count))
            pump(0.06)
            focused()
            box = target.client.english
            # Hit-test inside an opaque glyph, not the transparent margin.
            rendered = overlay.grab().toImage()
            pixels = np.frombuffer(rendered.bits(), dtype=np.uint8).reshape(
                rendered.height(), rendered.width(), 4
            )
            y, x = np.argwhere(pixels[:, :, 1] > 200)[0]
            assert gui.WindowFromPoint((box.x + int(x), box.y + int(y))) == hwnd

        for i in range(3):
            show(i)
            pump(0.32)
        print("display-only: foreground, styles and hit-test OK", flush=True)
        overlay.hide()
        errors = []
        for combined in [False, True]:
            for backend, name in enumerate(BACKENDS):
                focused()
                session = Session(target, backend, backend + 1 + 3 * int(combined))
                if combined:
                    show(0)
                worker.select(session)
                reads, markers, lines, overlays = [], set(), set(), set()
                start = time.monotonic()
                last = 0
                with mss.MSS() as desktop:
                    for i in range(60):
                        pump(0.1)
                        focused()
                        if combined and i % 5 == 2:
                            show(i)
                            box = target.client.english
                            band = np.asarray(
                                desktop.grab(
                                    {"left": box.x, "top": box.y, "width": box.w, "height": box.h}
                                )
                            )
                            if (band[:, :, 1] > 200).sum() > 60:
                                overlays.add(zlib.crc32(band))
                        snap = worker.latest
                        if snap.image is not None and snap.sequence > last:
                            last = snap.sequence
                            reads.append(snap.read_ms)
                            h, w, _ = snap.image.shape
                            b, _g, r = map(int, snap.image[h // 2, w // 10])
                            if abs(r - b) > 120:
                                markers.add(r > b)
                            text = snap.image[:, w // 4 : 3 * w // 4, 1]
                            if (text > 200).sum() > 60:
                                lines.add(zlib.crc32(text.tobytes()))
                        if len(reads) >= 15 and time.monotonic() - start > 2:
                            break
                ok = len(markers) == 2 and len(lines) == 2 and (not combined or len(overlays) >= 2)
                print(
                    name.split()[0],
                    "combined" if combined else "capture",
                    snap.status,
                    len(reads),
                    "frames",
                    len(markers),
                    "colors",
                    len(lines),
                    "lines",
                    len(overlays),
                    "English bands",
                    "median ms",
                    round(float(np.median(reads)), 3) if reads else "-",
                    "OK" if ok else "CHECK",
                    flush=True,
                )
                if not ok:
                    errors.append(name)
                overlay.hide()
                worker.select(None)
                assert worker.latest.image is None
                pump(0.25)
        # Independent desktop duplication check outside the application capture loop.
        focused()
        check = DXGI(target)
        check.region = target.client.english.relative(target.monitor)
        try:
            for i in range(3):
                show(i)
                pump(0.25)
                focused()
                band = check.read()
                if band is not None:
                    print(
                        "DXGI English probe",
                        i,
                        "bright pixels",
                        int((band[:, :, 1] > 200).sum()),
                        "background BGR",
                        band[0, 0].tolist(),
                        flush=True,
                    )
        finally:
            check.close()
        return int(bool(errors))
    finally:
        overlay.hide()
        if (
            hwnd
            and gui.IsWindow(hwnd)
            and win32process.GetWindowThreadProcessId(hwnd)[1] == child.pid
        ):
            gui.PostMessage(hwnd, 0x10, 0, 0)
        worker.shutdown()
        child.wait(timeout=5)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["window", "borderless", "exclusive"])
    raise SystemExit(probe(parser.parse_args().mode))
