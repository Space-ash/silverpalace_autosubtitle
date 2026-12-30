"""Opt-in interactive test, reporting only timings, counts and non-content states."""

import argparse
import itertools
import time
from difflib import SequenceMatcher
from statistics import median

from live import select_game
from PySide6.QtWidgets import QApplication

from spas.game import foreground
from spas.overlay import Overlay
from spas.pipeline import Listener
from spas.resolver import Resolver
from spas.worker import Session, Worker


def run(seconds, backend, resolver=None):
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    identity = select_game()
    worker = Worker()
    listener = Listener(worker, resolver)
    overlay = Overlay()
    worker.start()
    listener.start()
    target = None
    session = None
    active = 0
    token = 0
    deadline = time.perf_counter() + 240
    seen = None
    texts = []
    times = []
    matches = 0
    hidden = 0
    print("Waiting for game", flush=True)
    try:
        while active < seconds and time.perf_counter() < deadline:
            app.processEvents()
            time.sleep(0.025)
            now = time.perf_counter()
            current = foreground(identity)
            if current != target:
                target = current
                token += 1
                session = Session(target, backend, token) if target else None
                overlay.hide()
                worker.select(session)
                prev = now
                print("Foreground", bool(target), flush=True)
            if not target:
                continue
            active += now - prev
            prev = now
            state = listener.latest
            if state.session != session:
                continue
            result = state.result
            if result is None:
                if overlay.isVisible():
                    hidden += 1
                    overlay.hide()
                continue
            if result.ticket == seen:
                continue
            seen = result.ticket
            reading = result.reading
            hit = result.match
            if hit and hit.line:
                overlay.display(target, hit.line.en)
                matches += 1
            elif not resolver:
                overlay.display(
                    target, f"OCR   /   {len(times) + 1:02d}   /   {len(reading.text)} characters"
                )
            else:
                overlay.hide()
            texts.append(reading.text)
            times.append(result.ocr_ms)
            print(
                round(active, 1),
                state.generation,
                len(reading.text),
                round(reading.confidence, 2),
                "ms",
                round(result.ocr_ms),
                "match",
                state.status,
                round(hit.score, 1) if hit else "-",
                "discarded",
                state.discarded,
                flush=True,
            )
        print(
            "Active",
            round(active, 1),
            "readings",
            len(times),
            "different",
            sum(SequenceMatcher(None, a, b).ratio() < 0.6 for a, b in itertools.pairwise(texts)),
            "median",
            round(median(times)) if times else "-",
            "shown",
            matches,
            "hidden",
            hidden,
            flush=True,
        )
    finally:
        overlay.close()
        worker.select(None)
        listener.shutdown()
        worker.shutdown()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--seconds", type=int, default=24)
    parser.add_argument("--english", action="store_true")
    parser.add_argument("--backend", type=int, default=2, choices=range(3))
    args = parser.parse_args()
    run(args.seconds, args.backend, Resolver() if args.english else None)
