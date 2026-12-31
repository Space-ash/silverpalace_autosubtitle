from dataclasses import replace

import pytest

from spas.latency import Latency, Timing, percentiles


def test_monotonic_stages_and_percentiles():
    timing = Timing(
        changed_at=1.1,
        detected_at=1.11,
        candidate_at=1.3,
        submitted_at=1.312,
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
    assert stages["变化至上屏"] == pytest.approx(445)
    assert stages["变化至候选"] == pytest.approx(200)
    assert stages["首次变化至末次变化"] == pytest.approx(50)
    assert stages["末次变化至候选"] == pytest.approx(150)
    assert stages["OCR 排队"] == pytest.approx(8)
    assert stages["确认/OCR 至 UI"] == pytest.approx(11)
    assert stages["绘制至提交完成"] == pytest.approx(5)
    discarded = replace(timing, presented_at=None, received_at=None)
    assert "变化至丢弃" in discarded.stages(1.55)
    assert percentiles(range(1, 21)) == (10.5, 19)
    latency = Latency()
    latency.submitted_early("visual")
    latency.record("normal", timing, timing.presented_at, "test")
    assert "变化至上屏  445 / 445  (1)" in latency.report()
    assert "画面提前 OCR 提交 1 次" in latency.report()


def test_cold_counts_toward_all_shown_without_entering_normal_distribution():
    timing = Timing(1.0, 1.01, 1.2, 1.21, presented_at=2.0, cold=True)
    latency = Latency()
    latency.record("cold", timing, timing.presented_at, "cold")
    report = latency.report()
    assert "全部上屏  ·  1 条" in report
    assert "冷启动识别  ·  1 条" in report
    assert "常规识别  ·  0 条" in report


def test_prediction_without_ocr_timestamps_has_no_uptime_duration():
    timing = Timing(5204.2, 5204.21, 5204.3, 5204.4, received_at=5204.503, presented_at=5204.51)
    stages = timing.stages(timing.presented_at, "prediction")
    assert "确认/OCR 至 UI" not in stages
    assert stages["预测请求至 UI"] == pytest.approx(103)
    assert stages["变化至上屏"] == pytest.approx(310)
    assert "OCR" not in stages


def test_actual_first_display_share_excludes_second_display_of_corrected_turn():
    timing = Timing(1.0, 1.01, 1.2, 1.21, presented_at=2.0)
    latency = Latency()
    latency.record("prediction", timing, 2.0, "first", turn=(1, 1, 1))
    latency.record("correction", timing, 2.0, "corrected", turn=(1, 1, 1))
    latency.record("correction", timing, 2.0, "first OCR", turn=(1, 1, 2))
    assert "预测实际首次上屏占比 50.0%（1/2）" in latency.report()
    assert "OCR 首次上屏  ·  1 条" in latency.report()
