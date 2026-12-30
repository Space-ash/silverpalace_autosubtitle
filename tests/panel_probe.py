"""Foreground-only manual integration run using the production panel and hotkeys."""

import argparse
import time
from ctypes import windll
from statistics import median

from live import score_overlay, select_game
from PySide6.QtWidgets import QApplication

from spas.app import Panel
from spas.game import foreground


def pressed(vk):
    return bool(windll.user32.GetAsyncKeyState(vk) & 0x8000)


def probe(seconds, backend, wait_text, wall_seconds, test_caption):
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    identity = select_game()
    panel = Panel()
    for i in range(panel.windows.count()):
        if panel.windows.itemData(i) == identity:
            panel.windows.setCurrentIndex(i)
            break
    else:
        panel.close()
        raise RuntimeError("Client no longer present")
    panel.backend.setCurrentIndex(backend)
    if test_caption:
        # Exercise the real overlay and hotkeys without needing a Wiki match.
        panel.dialogue = lambda _snap, _info: "SPAS shortcut test"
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
    f8_down = False
    f8_presses = 0
    alternate_down = False
    alternate_presses = 0
    pauses = 0
    previous_pause = False
    try:
        panel.start.click()
        print("Waiting for foreground", flush=True)
        last_visible = None
        while active < seconds and time.perf_counter() - start < wall_seconds:
            app.processEvents()
            time.sleep(0.015)
            now = time.perf_counter()
            dt, prev = now - prev, now
            if foreground(identity):
                down = pressed(0x77)
                if down and not f8_down:
                    f8_presses += 1
                    print("Physical F8 down", f8_presses, flush=True)
                f8_down = down
                alternate = all(pressed(vk) for vk in (0x10, 0x11, 0x50))
                if alternate and not alternate_down:
                    alternate_presses += 1
                    print("Physical Ctrl+Shift+P down", alternate_presses, flush=True)
                alternate_down = alternate
            else:
                f8_down = False
                alternate_down = False
            if panel.paused and not previous_pause:
                pauses += 1
                print(
                    "Hotkey paused",
                    not panel.overlay.isVisible(),
                    panel.worker.latest.session is None,
                    flush=True,
                )
            previous_pause = panel.paused
            if mode != (bool(panel.target), panel.paused, panel.hidden_text):
                mode = (bool(panel.target), panel.paused, panel.hidden_text)
                print(
                    "Foreground, paused, hidden",
                    mode,
                    "conflicts",
                    panel.hotkeys.errors,
                    flush=True,
                )
            if not panel.target:
                last_visible = None
                continue
            state = panel.listener.latest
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
            visible = panel.overlay.isVisible()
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
            if visible and result and result.match.line and panel.last_ticket == last:
                shown += dt
                if now > screen_at:
                    score = score_overlay(panel.overlay, panel.target)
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
            "physical_f8",
            f8_presses,
            "physical_alt",
            alternate_presses,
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
