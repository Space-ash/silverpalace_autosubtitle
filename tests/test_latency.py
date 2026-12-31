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


def test_static_false_prediction_and_unverified_visibility_are_separate():
    timing = Timing(1.0, 1.01, 1.2, 1.21)

    # Tickets used by the display ledger have identity independently of timing.
    class Ticket:
        def __init__(self, timing):
            self.timing = timing

    first, second = Ticket(timing), Ticket(timing)
    latency = Latency()
    latency.prediction_started()
    latency.prediction_presented(first)
    latency.prediction_finished(first, "same_as_previous", 1.5)
    latency.prediction_removed(first, 1.3, 1.52)
    latency.prediction_started()
    latency.prediction_presented(second)
    latency.prediction_removed(second, 1.4, 1.55)
    latency.prediction_finished(second, "unverified", 1.6, "outline_changed")
    assert latency.samples["wrong_visible"][0]["可见时长"] == pytest.approx(220)
    assert latency.samples["unverified_visible"][0]["可见时长"] == pytest.approx(150)
    report = latency.report()
    assert "实际已上屏的静态误预测 1 次  ·  上屏后取消 2 次" in report
    assert "已验证准确率 0.0%" in report and "未验证比例 50.0%" in report


def test_identical_cross_ticket_redraw_and_blank_are_counted_without_intentional_hidden_time():
    latency = Latency()
    latency.subtitle_presented("English caption", "1", "prediction", 1.0)
    latency.subtitle_presented("English caption", "1", "recognition", 1.2, reused=True)
    latency.subtitle_presented("English caption", "1", "recognition", 1.25, reused=True)
    latency.subtitle_presented("", None, None, 1.3)
    latency.subtitle_presented("", None, None, 1.35)
    latency.subtitle_presented("English caption", "1", "retry", 1.5)
    latency.reset_display_history()
    latency.subtitle_presented("English caption", "1", "resume", 2.0)
    assert latency.turns["same_pixels_reused"] == 1
    assert latency.turns["same_id_after_blank"] == 1
    assert latency.turns["same_english_repainted"] == 1
    assert latency.samples["same_english_gap"][0]["空白时长"] == pytest.approx(200)
    assert len(latency.samples["same_english_gap"]) == 1


def test_render_metrics_distinguish_ui_wait_layout_window_and_win32_submission():
    timing = Timing(
        1,
        1,
        1,
        1,
        published_at=2,
        received_at=2.1,
        dispatch_at=2.12,
        painted_at=2.2,
        layout_ms=45,
        surface_ms=11,
        window_ms=20,
        layer_started_at=2.22,
        layer_submitted_at=2.24,
        presented_at=2.25,
    )
    stages = timing.stages(timing.presented_at)
    assert stages["发布至 UI 取用"] == pytest.approx(100)
    assert stages["UI 取用至绘制调用"] == pytest.approx(20)
    assert stages["文本布局与字形"] == 45 and stages["图层位图分配"] == 11
    assert stages["Win32 图层窗口创建"] == 20
    assert stages["Win32 图层提交"] == pytest.approx(20)
