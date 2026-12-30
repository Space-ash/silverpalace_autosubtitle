from dataclasses import replace

import pytest

from spas.latency import Latency, Timing, percentiles


def test_monotonic_stages_and_percentiles():
    timing = Timing(
        changed_at=1.1,
        detected_at=1.11,
        candidate_at=1.3,
        submitted_at=1.312,
        input_at=1.0,
        read_ms=17,
        started_at=1.32,
        recognized_at=1.52,
        finished_at=1.521,
        confirmed_at=1.4,
        received_at=1.532,
        painted_at=1.54,
        presented_at=1.545,
        ocr_ms=200,
        match_ms=1,
        outline_at=1.15,
    )
    stages = timing.stages(1.545)
    assert stages["按键至上屏"] == pytest.approx(545)
    assert stages["变化至上屏"] == pytest.approx(445)
    assert stages["变化至候选"] == pytest.approx(200)
    assert stages["首次变化至末次变化"] == pytest.approx(50)
    assert stages["末次变化至候选"] == pytest.approx(150)
    assert stages["OCR 排队"] == pytest.approx(8)
    assert stages["确认/OCR 至 UI"] == pytest.approx(11)
    assert stages["绘制至提交完成"] == pytest.approx(5)
    discarded = replace(timing, input_at=None, presented_at=None, received_at=None)
    assert "按键至丢弃" not in discarded.stages(1.55)
    assert "变化至丢弃" in discarded.stages(1.55)
    assert percentiles(range(1, 21)) == (10.5, 19)
    latency = Latency()
    latency.advance()
    latency.submitted_early("visual")
    latency.record("normal", timing, timing.presented_at, "test")
    assert "按键至上屏  545 / 545  (1)" in latency.report()
    assert "推进输入 1 次  ·  提前 OCR 提交 1 次（按键 0 / 画面 1）" in latency.report()


def test_cold_counts_toward_all_shown_without_entering_normal_distribution():
    timing = Timing(1.0, 1.01, 1.2, 1.21, presented_at=2.0, cold=True)
    latency = Latency()
    latency.record("cold", timing, timing.presented_at, "cold")
    report = latency.report()
    assert "全部上屏  ·  1 条" in report
    assert "冷启动识别  ·  1 条" in report
    assert "常规识别  ·  0 条" in report
