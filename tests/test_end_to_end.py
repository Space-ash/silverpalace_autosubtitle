"""Offline integration test, real ONNX CPU inference, no game input."""

import json
from concurrent.futures import ThreadPoolExecutor

import numpy as np
from test_database import fixture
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
