"""Interactive Silver Palace test. Never activate the game or persist pixels/text."""

import argparse
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

import numpy as np
import win32gui
from PySide6.QtWidgets import QApplication

from spas.capture import BACKENDS
from spas.game import foreground, list_windows
from spas.ocr import recognize
from spas.overlay import Overlay, test_sentence
from spas.worker import Session, Worker


def select_game():
    candidates = [
        identity
        for title, identity in list_windows()
        if title.split("  ·  ")[0].casefold() == "silverpalaceclient-win64-shipping.exe"
    ]
    if len(candidates) != 1:
        raise SystemExit("Expected exactly one visible Silver Palace game client")
    return candidates[0]


def score_overlay(overlay, target):
    import mss

    box = target.client.english
    rendered = overlay.frame
    if rendered is None:
        return None
    if (rendered.width(), rendered.height()) != (box.w, box.h):
        return None
    rgba = np.frombuffer(rendered.constBits(), np.uint8).reshape(box.h, box.w, 4)
    white = (rgba[:, :, 1] > 240) & (rgba[:, :, 3] > 250)
    outline = (rgba[:, :, 1] < 15) & (rgba[:, :, 3] > 250)
    if not white.any() or not outline.any():
        return None
    with mss.MSS() as screen:
        if foreground((target.hwnd, target.pid)) != target:
            return None
        actual = np.asarray(
            screen.grab({"left": box.x, "top": box.y, "width": box.w, "height": box.h})
        )
        return min(
            float(np.mean(actual[:, :, 1][white] > 215)),
            float(np.mean(actual[:, :, 1][outline] < 40)),
        )


def run(mode, seconds, timeout, backend):
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    identity = select_game()
    overlay = Overlay()
    worker = Worker()
    worker.start()
    session_id = 0
    deadline = time.perf_counter() + timeout
    pool = ThreadPoolExecutor(max_workers=1)
    try:
        for index in (
            [None] if mode == "display" else ([backend] if backend is not None else range(3))
        ):
            name = BACKENDS[index].split()[0] if index is not None else "Display"
            target = None
            active = 0
            reads, scores, levels, texts = [], [], [], []
            black = changed = checks = hits = feedback = completed = 0
            ocr_ms = []
            job = None
            last_status = ""
            print("Waiting for game foreground:", name, mode, flush=True)
            while active < seconds:
                app.processEvents()
                time.sleep(0.025)
                now = time.perf_counter()
                if now > deadline:
                    raise SystemExit("Foreground time insufficient")
                current = foreground(identity)
                if current != target:
                    overlay.hide()
                    worker.select(None)
                    if job is not None:
                        job.cancel()
                        job = None
                    target = current
                    if not target:
                        print("Paused: focus lost, frame cleared", flush=True)
                        continue
                    session_id += 1
                    previous = now
                    shown = -1
                    last = prev_changed = 0
                    next_ocr = next_probe = 0
                    if index is not None:
                        worker.select(Session(target, index, session_id))
                    print("Active", name, target.client, target.dpi, target.device, flush=True)
                if target is None:
                    continue
                active += now - previous
                previous = now
                if mode != "capture":
                    count = int(active)
                    if count != shown:
                        shown = count
                        if not overlay.display(target, f"{name}   /   {test_sentence(count)}"):
                            raise RuntimeError("Window styles missing")
                        painted = now
                    elif now - painted > 0.18 and now >= next_probe:
                        box = target.client.english
                        checks += 1
                        if (
                            win32gui.WindowFromPoint((box.x + box.w // 2, box.y + box.h // 2))
                            == target.hwnd
                        ):
                            hits += 1
                        if mode == "combined":
                            score = score_overlay(overlay, target)
                            if score is not None:
                                scores.append(score)
                        next_probe = now + 0.9
                if index is None:
                    continue
                snap = worker.latest
                if snap.status != last_status:
                    last_status = snap.status
                    if last_status.startswith("采集失败"):
                        print("Capture error", last_status, flush=True)
                if job is not None and job.done():
                    text, confidence, elapsed = job.result()
                    ocr_ms.append(elapsed)
                    completed += 1
                    feedback += int(
                        any(
                            term in text.casefold()
                            for term in ("lanterns", "burning", "bridge", "meet me")
                        )
                    )
                    # Only aggregate counts leave memory.
                    zh = "".join(c for c in text if "一" <= c <= "鿿")
                    if len(zh) >= 3 and confidence >= 0.75:
                        texts.append(zh)
                    job = None
                if snap.image is None or snap.sequence == last:
                    continue
                changed += max(0, snap.changed - prev_changed)
                last, prev_changed = snap.sequence, snap.changed
                reads.append(snap.read_ms)
                black += int(snap.image.max() < 8)
                levels.append(float(snap.image.mean()))
                if job is None and now >= next_ocr:
                    job = pool.submit(read_line, snap.image)
                    next_ocr = now + 0.65
            overlay.hide()
            worker.select(None)
            app.processEvents()
            stable = [t for t, n in Counter(texts).items() if n >= 2]
            distinct = any(
                SequenceMatcher(None, a, b).ratio() < 0.6
                for i, a in enumerate(stable)
                for b in stable[i + 1 :]
            )
            print(
                name,
                mode,
                "frames",
                len(reads),
                "changed",
                changed,
                "black",
                black,
                "median_ms",
                round(float(np.median(reads)), 3) if reads else "-",
                "mean_level",
                round(float(np.mean(levels)), 1) if levels else "-",
                "OCR_hits",
                len(texts),
                "/",
                completed,
                "ocr_median_ms",
                round(float(np.median(ocr_ms))) if ocr_ms else "-",
                "English_feedback",
                feedback,
                "repeated_zh",
                len(stable),
                "distinct_lines",
                distinct,
                "hit_tests",
                hits,
                "/",
                checks,
                "overlay_matches",
                sum(s > 0.85 for s in scores),
                "/",
                len(scores),
                "score",
                round(float(np.median(scores)), 3) if scores else "-",
                "last",
                last_status,
                flush=True,
            )
            time.sleep(0.25)
    finally:
        overlay.close()
        worker.shutdown()
        pool.shutdown(wait=True, cancel_futures=True)


def read_line(image):
    start = time.perf_counter()
    text, score = recognize(image)
    return text, score, (time.perf_counter() - start) * 1000


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["display", "capture", "combined"])
    parser.add_argument("--seconds", type=int, default=10)
    parser.add_argument("--timeout", type=int, default=180)
    parser.add_argument("--backend", type=int, choices=range(3))
    args = parser.parse_args()
    run(args.mode, args.seconds, args.timeout, args.backend)
