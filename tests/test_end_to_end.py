"""Offline integration test, real ONNX CPU inference, no game input."""

import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from test_database import fixture, line
from test_dialogue import strip

from spas.database import build
from spas.geometry import Rect, Target
from spas.pipeline import Pipeline
from spas.resolver import Resolver
from spas.worker import Session, Snapshot


def test_offline_continuous_switch(tmp_path):
    source = tmp_path / "demo.json"
    source.write_text(json.dumps(fixture()), encoding="utf8")
    path = tmp_path / "dialogue.sqlite3"
    build(source, path)
    rect = Rect(0, 0, 2560, 1440)
    session = Session(Target(1, 1, rect, rect, rect, "fixture", 96), 0, 1)
    resolver = Resolver(path)
    with ThreadPoolExecutor(max_workers=1) as pool:
        flow = Pipeline(pool, resolver)

        def step(n, image):
            return flow.step(Snapshot(session, n, timestamp=n * 0.2, image=image), n * 0.2)

        try:
            a, b = strip(), strip(text="我们明天再见")
            assert not step(1, a).result
            step(2, a)
            flow.job.result(timeout=40)
            one = step(3, a).result.match
            assert one.line.en == "The moon is beautiful tonight."
            assert step(4, a).result.match is one and flow.job is None
            assert step(5, b).result is None
            step(6, b)
            flow.job.result(timeout=40)
            two = step(7, b).result.match
            assert two.line.en == "See you tomorrow."
            assert step(8, np.zeros_like(b)).result is None
        finally:
            pool.submit(resolver.close).result(timeout=5)


def test_real_cpu_ocr_verifies_prediction_from_cached_scene(tmp_path):
    data = fixture()
    data["tasks"]["1"]["scenarios"][0]["blocks"] = [line(20, 1), line(10, 2)]
    source = tmp_path / "linear.json"
    source.write_text(json.dumps(data), encoding="utf8")
    path = tmp_path / "dialogue.sqlite3"
    build(source, path)
    rect = Rect(0, 0, 2560, 1440)
    session = Session(Target(1, 1, rect, rect, rect, "fixture", 96), 0, 1)
    resolver = Resolver(path)
    with ThreadPoolExecutor(max_workers=1) as pool:
        flow = Pipeline(pool, resolver, predict=True)

        def step(n, image):
            return flow.step(Snapshot(session, n, timestamp=n / 10, image=image), n / 10)

        try:
            a, b = strip(), strip(text="我们明天再见")
            assert not step(1, a).result and not step(2, a).result
            flow.job.result(timeout=40)
            assert step(3, a).story.confirmed.node == "20"
            assert not step(4, b).result
            predicted = step(5, b).result
            assert (
                predicted.source == "prediction" and predicted.match.line.en == "See you tomorrow."
            )
            flow.job.result(timeout=40)
            verified = step(6, b)
            assert verified.story.confirmed.node == "10"
            assert verified.result.source == "verified"
            assert verified.result.display_ticket == predicted.ticket
        finally:
            pool.submit(resolver.close).result(timeout=5)
