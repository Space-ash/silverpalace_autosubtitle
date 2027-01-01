"""Foreground-only manual integration run using the production panel and hotkeys."""

import argparse
import time
from statistics import median

from live import score_overlay, select_game
from PySide6.QtWidgets import QApplication

from spas.app import Panel
from spas.service import Mode


def probe(seconds, backend, wait_text, wall_seconds, test_caption):
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    identity = select_game()
    panel = Panel()
    service = panel.service
    for i in range(panel.windows.count()):
        window = panel.windows.itemData(i)
        if window and window.identity == identity:
            panel.windows.setCurrentIndex(i)
            break
    else:
        panel.close()
        raise RuntimeError("Client no longer present")
    panel.backend.setCurrentIndex(backend)
    if test_caption:
        display = service.overlay.display

        def test_display(target, text, **kwargs):
            return display(target, text or "SPAS shortcut test", **kwargs)

        service.overlay.display = test_display
    active = shown = 0.0
    results = []
    displayed = set()
    verified = set()
    ocr = []
    last = None
    screen_at = 0
    samples = 0
    start = prev = time.perf_counter()
    mode = None
    pauses = 0
    previous_pause = False
    try:
        panel.begin(Mode.LISTEN)
        print("Waiting for foreground", flush=True)
        last_visible = None
        while active < seconds and time.perf_counter() - start < wall_seconds:
            app.processEvents()
            time.sleep(0.015)
            now = time.perf_counter()
            dt, prev = now - prev, now
            if service.paused and not previous_pause:
                pauses += 1
                print(
                    "Hotkey paused",
                    not service.overlay.isVisible(),
                    service.worker.latest.session is None,
                    flush=True,
                )
            previous_pause = service.paused
            if mode != (bool(service.target), service.paused, service.hidden_text):
                mode = (bool(service.target), service.paused, service.hidden_text)
                print(
                    "Foreground, paused, hidden",
                    mode,
                    "conflicts",
                    service.hotkeys.errors,
                    flush=True,
                )
            if not service.target:
                last_visible = None
                continue
            state = service.listener.latest
            result = state.result
            if (
                wait_text
                and not results
                and not (
                    result
                    and len(result.reading.text) >= 4
                    and result.reading.confidence > 0.8
                    and result.match.score > 60
                )
            ):
                continue
            active += dt
            visible = service.overlay.isVisible()
            if visible != last_visible:
                last_visible = visible
                print(round(active, 1), "subtitle", "shown" if visible else "hidden", flush=True)
            if result and result.ticket != last:
                last = result.ticket
                ocr.append(result.ocr_ms)
                results.append(last)
                print(
                    round(active, 1),
                    state.generation,
                    len(result.reading.text),
                    round(result.reading.confidence, 3),
                    state.status,
                    round(result.match.score, 2),
                    "ocr",
                    round(result.ocr_ms),
                    "match",
                    round(result.match_ms, 1),
                    "discarded",
                    state.discarded,
                    flush=True,
                )
            if visible and result and result.match.line and service.rendered_ticket == last:
                shown += dt
                if now > screen_at:
                    score = score_overlay(service.overlay, service.target)
                    screen_at = now + 0.45
                    samples += 1
                    if score and score > 0.85:
                        verified.add(result.match.line.id)
                displayed.add(result.match.line.id)
        print(
            "active",
            round(active, 1),
            "results",
            len(results),
            "unique_matches",
            len(displayed),
            "screen_verified_ids",
            len(verified),
            "probes",
            samples,
            "visible_s",
            round(shown, 1),
            "ocr_median",
            round(median(ocr)) if ocr else "-",
            "pauses",
            pauses,
            flush=True,
        )
    finally:
        panel.close()
        app.processEvents()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=40)
    parser.add_argument("--backend", type=int, choices=range(3), default=2)
    parser.add_argument("--wait-text", action="store_true")
    parser.add_argument("--wall-seconds", type=int, default=150)
    parser.add_argument("--test-caption", action="store_true")
    args = parser.parse_args()
    probe(args.seconds, args.backend, args.wait_text, args.wall_seconds, args.test_caption)
