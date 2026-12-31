import json
from concurrent.futures import Future
from dataclasses import replace

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication
from test_database import fixture, line
from test_dialogue import strip
from test_overlay import DOUBLE, pixels, rows

from spas import overlay, pipeline
from spas.database import Library, build
from spas.detection import VisualChange, locate
from spas.geometry import Rect, Target
from spas.latency import Latency
from spas.model import Match, Position
from spas.pipeline import HANDOFF_SECONDS, VERIFY_SECONDS, Pipeline, Result
from spas.reading import Reading
from spas.resolver import Resolver
from spas.story_graph import Kind
from spas.worker import BURST_GAP, BURST_SECONDS, Session, Snapshot, Worker

TEXT = (
    "沿着河岸一直往前走就能看见老木桥还有那座很高的钟楼",
    "把那封信送给河边的守夜人",
    "我们明天在茶馆见面",
    "窗边的灯笼还在发亮",
    "选择沿河的小路",
)
EN = (
    DOUBLE,
    "Give the letter to the guard.",
    "See you at the tea house tomorrow.",
    "The lantern by the window is still lit.",
    "Take the path along the river.",
)


class Recognition:
    def submit(self, _, ticket, image, region, resolve, context, enhanced):
        self.context = context
        self.future = Future()
        return self.future


class Run:
    def __init__(self, tmp_path, predict=True, blocks=None, other=()):
        data = fixture()
        data["speakers"]["2"] = {"zh": "阿星"}
        data["texts"] = {
            str(i): {"zh": zh, "en": en}
            for i, (zh, en) in enumerate(zip(TEXT, EN, strict=True), start=1)
        }
        scenes = data["tasks"]["1"]["scenarios"]
        scenes[0]["blocks"] = blocks or [line(i, i) for i in range(1, 5)]
        for index, scene in enumerate(other, start=2):
            data["tasks"][str(index)] = {"scenarios": [{"id": 10, "blocks": scene}]}
        source = tmp_path / "fixture.json"
        self.path = tmp_path / "dialogue.sqlite3"
        source.write_text(json.dumps(data), encoding="utf-8")
        build(source, self.path)
        self.resolver = Resolver(self.path)
        self.pool = Recognition()
        self.latency = Latency()
        self.flow = Pipeline(self.pool, self.resolver, self.latency, predict=predict)
        rect = Rect(0, 0, 2560, 1440)
        self.session = Session(Target(1, 2, rect, rect, rect, "fixture", 96), 2, 1)
        self.frames = (
            strip(text=TEXT[0][:23], second=TEXT[0][23:]),
            *(strip(text=text) for text in TEXT[1:]),
        )
        self.index = 0
        self.snap = None

    def frame(self, n, time=None, *, stream=1):
        self.index += 1
        stamp = self.index / 10 if time is None else time
        self.snap = Snapshot(
            self.session,
            self.index,
            timestamp=stamp,
            captured_at=stamp,
            image=self.frames[n] if n is not None else None,
            stream=stream,
        )
        return self.flow.step(self.snap, stamp)

    def ocr(self, n, confidence=0.99, speaker=""):
        reading = Reading(TEXT[n], confidence, speaker)
        hit = self.resolver(reading, self.pool.context)
        scene = self.resolver.load_scene(hit.position) if hit.position else None
        ticket = self.flow.ticket
        result = Result(ticket, reading, hit, 40, 1, ticket.timing, scene=scene)
        self.pool.future.set_result(result)
        return hit

    def initial(self):
        assert self.frame(0).result is None
        assert self.frame(0).result is None
        self.ocr(0)
        state = self.frame(0)
        assert state.result.match.line.en == EN[0]
        return state


@pytest.fixture
def run(tmp_path):
    fixture = Run(tmp_path)
    try:
        yield fixture
    finally:
        fixture.resolver.close()


def test_consecutive_predictions_keep_confirmed_pixels_and_replace_wrapped_frame(run, monkeypatch):
    loads = []
    load_scene = Library.load_scene

    def record_load(library, task, scene):
        loads.append((task, scene))
        return load_scene(library, task, scene)

    monkeypatch.setattr(Library, "load_scene", record_load)
    qt = QApplication.instance() or QApplication([])
    layer = overlay.Overlay()
    layer.hwnd = 1
    monkeypatch.setattr(layer, "isVisible", lambda: True)
    monkeypatch.setattr(overlay.gui, "GetWindowLong", lambda *_: overlay.STYLES)
    submits = []
    monkeypatch.setattr(
        overlay, "submit_frame", lambda _, box, frame: submits.append(bytes(frame.constBits()))
    )

    def display(result):
        return layer.display(run.session.target, result.match.line.en, ticket=result.display_ticket)

    initial = run.initial()
    assert initial.story.confirmed.position.path == "0" and initial.story.next_kind == Kind.LINEAR
    assert display(initial.result)
    assert run.frame(1).result is None
    predicted = run.frame(1).result
    assert predicted.source == "prediction" and predicted.match.line.en == EN[1]
    assert run.flow.state.story.confirmed.position.path == "0"
    assert run.flow.state.story.predicted.position.path == "1"
    assert display(predicted)
    run.ocr(1)
    verified = run.frame(1).result
    assert verified.source == "verified" and verified.display_ticket == predicted.ticket
    assert run.flow.state.story.confirmed.position.path == "1"
    assert display(verified) and len(submits) == 2
    assert rows(run.session.target, submits[0]) == 2
    assert rows(run.session.target, submits[1]) == 1
    assert submits[1] == pixels(run.session.target, EN[1])
    assert run.frame(2).result is None
    predicted = run.frame(2).result
    assert predicted.source == "prediction" and predicted.match.line.en == EN[2]
    run.ocr(2)
    assert run.frame(2).result.source == "verified"
    assert run.latency.predictions == {"eligible": 2, "attempted": 2, "correct": 2}
    assert len(run.latency.samples["confirmation"]) == 2
    assert loads == [("1", "10")]
    qt.processEvents()


def test_skipped_line_is_corrected_in_place_and_relocated(tmp_path):
    run = Run(tmp_path, blocks=[line(1, 1), line(2, 2), line(3, 3)], other=[[line(1, 4)]])
    try:
        run.initial()
        assert run.frame(3).result is None
        predicted = run.frame(3).result
        assert predicted.match.line.en == EN[1]
        run.ocr(3)
        corrected = run.frame(3)
        assert corrected.result.source == "correction" and corrected.result.match.line.en == EN[3]
        assert corrected.story.confirmed.position == Position("2", "10", "0")
        assert corrected.story.predicted is None and corrected.story.next_kind == Kind.END
        run.latency.prediction_removed(predicted.ticket, 0.51, 0.615)
        assert run.latency.samples["wrong_visible"][0]["可见时长"] == pytest.approx(105)
    finally:
        run.resolver.close()


def test_rapid_changes_cancel_pending_instead_of_advancing_twice(run):
    run.initial()
    assert run.frame(1).result is None
    predicted = run.frame(1).result
    assert predicted.source == "prediction"
    assert run.frame(2).result is None
    run.ocr(1)
    assert run.frame(2).result is None
    assert run.flow.discarded == 1 and run.flow.tracker.predicted_node is None
    run.ocr(2)
    restored = run.frame(2)
    assert restored.result.source == "ocr" and restored.story.confirmed.position.path == "2"
    assert run.latency.predictions["attempted"] == run.latency.predictions["unverified"] == 1


@pytest.mark.parametrize("focus_lost", [False, True])
def test_restart_or_focus_loss_invalidates_old_results(run, focus_lost):
    run.initial()
    run.frame(1)
    assert run.frame(1).result.source == "prediction"
    if focus_lost:
        run.session = replace(run.session, generation=2)
    assert run.frame(0, stream=2).result is None
    run.ocr(1)
    state = run.frame(0, stream=2)
    assert state.result is None and state.story.confirmed is None
    assert run.flow.discarded == 1
    assert run.latency.predictions["unverified"] == 1


def test_first_timeout_poll_after_hard_limit_clears_and_falls_back_to_regular_ocr(run):
    run.initial()
    run.frame(1)
    predicted = run.frame(1).result
    run.ocr(1, 0.7)
    assert run.frame(1).result is predicted  # One attempt on a stable, enhanced crop.
    run.ocr(1, 0.7)
    assert run.frame(1).result is predicted
    late = 0.5 + VERIFY_SECONDS + HANDOFF_SECONDS + 0.01
    state = run.flow.step(run.snap, late)
    assert not state.result and state.story.confirmed is None
    assert state.story.scene == ("1", "10") and not run.flow.tracker.context.trusted
    assert run.latency.predictions["unverified"] == 1
    assert run.latency.cancellations["timeout"] == 1
    if run.flow.job is None:
        run.frame(1, late + 0.01)
    run.ocr(1)
    state = run.frame(1, late + 0.09)
    assert state.result.source == "ocr" and state.story.confirmed.position.path == "1"


def start_timeout_handoff(run):
    run.initial()
    run.frame(1)
    predicted = run.frame(1).display
    run.ocr(1, 0.7)
    assert run.frame(1).display is predicted
    run.ocr(1, 0.7)
    assert run.frame(1).display is predicted
    soft_deadline = 0.5 + VERIFY_SECONDS
    # Dirty-frame capture backends can retain the last stable snapshot while nothing changes.
    assert run.flow.step(run.snap, soft_deadline + 0.01).display is predicted
    assert run.flow.pending.handing_off
    assert run.flow.pending.deadline == pytest.approx(soft_deadline + HANDOFF_SECONDS)
    return predicted


@pytest.mark.parametrize(
    ("actual", "source"), [(1, "verified"), (2, "correction"), (0, "restored")]
)
def test_handoff_replaces_only_after_ocr_without_any_blank(run, actual, source):
    prediction = start_timeout_handoff(run)
    run.ocr(actual)
    result = run.frame(1, 1.50).display
    assert result.source == source and result.match.line.en == EN[actual]
    assert run.flow.pending is None
    assert run.latency.turns["handoff_started"] == run.latency.turns["handoff_completed"] == 1
    assert run.latency.turns["handoff_same_english"] == int(actual == 1)
    assert not run.latency.cancellations["timeout"]
    if actual == 1:
        assert result.display_ticket == prediction.display_ticket
        assert result.ticket != prediction.ticket


@pytest.mark.parametrize("at_hard_limit", [False, True])
def test_completed_ocr_is_processed_before_the_deadline_rule(run, at_hard_limit):
    if at_hard_limit:
        predicted = start_timeout_handoff(run)
        stamp = 0.5 + VERIFY_SECONDS + HANDOFF_SECONDS
    else:
        run.initial()
        run.frame(1)
        predicted = run.frame(1).display
        stamp = 1.40
    run.ocr(1)
    verified = run.frame(1, stamp).display
    assert verified.source == "verified"
    assert verified.display_ticket == predicted.display_ticket
    assert not run.latency.cancellations["timeout"]


def test_handoff_has_a_hard_limit_even_if_ocr_lacks_a_new_confirming_frame(run):
    start_timeout_handoff(run)
    run.ocr(1)
    # The OCR future is done, but the capture used to submit it is still the newest one.
    assert run.flow.step(run.snap, 1.64).display is not None
    assert run.flow.step(run.snap, 1.66).display is None
    assert run.flow.pending is None
    assert run.latency.cancellations["timeout"] == 1


@pytest.mark.parametrize("interrupt", ["advance", "blank", "focus", "pause", "restart", "resize"])
def test_handoff_cancels_without_accepting_the_old_job(run, interrupt):
    start_timeout_handoff(run)
    run.frames += (np.zeros_like(run.frames[1]),)
    if interrupt in ("focus", "pause"):
        state = run.flow.step(Snapshot(), 1.45)
    elif interrupt == "restart":
        run.session = replace(run.session, generation=3)
        state = run.frame(1, 1.45, stream=2)
    elif interrupt == "resize":
        rect = Rect(0, 0, 1920, 1080)
        target = replace(run.session.target, client=rect)
        run.session = replace(run.session, target=target, generation=2)
        state = run.frame(1, 1.45, stream=2)
    else:
        state = run.frame(2 if interrupt == "advance" else 5, 1.45)
    assert state.display is None and run.flow.pending is None
    discarded = run.flow.discarded
    run.ocr(1)
    snap = run.snap if interrupt not in ("focus", "pause") else Snapshot()
    assert run.flow.step(snap, 1.48).display is None and run.flow.discarded == discarded + 1
    assert run.latency.predictions["unverified"] == 1


def test_confirmed_old_reading_retracts_prediction_immediately_and_disarms_it(run):
    original = run.initial().display
    run.frame(1)
    predicted = run.frame(1).result
    assert predicted.source == "prediction"
    run.ocr(0)
    restored = run.frame(1)
    assert restored.display.source == "restored"
    assert restored.display.display_ticket == original.display_ticket
    assert restored.display.match.line == original.match.line
    assert restored.story.predicted is None and restored.story.confirmed.position.path == "0"
    assert run.latency.predictions["same_as_previous"] == 1
    for _ in range(2):
        assert run.frame(2).display.match.line.en == EN[0]
    assert run.latency.predictions["attempted"] == 1


def test_exact_old_body_can_restore_known_translation_when_new_lookup_is_ambiguous(run):
    original = run.initial().display
    run.frame(1)
    assert run.frame(1).display.source == "prediction"
    ticket = run.flow.ticket
    run.pool.future.set_result(
        Result(
            ticket,
            Reading(TEXT[0], 0.99),
            Match("同文异译，无法消歧", 100, ambiguous=True),
            40,
            1,
            ticket.timing,
        )
    )
    state = run.frame(1)
    assert state.display.source == "restored"
    assert state.display.display_ticket == original.display_ticket
    assert state.story.confirmed.position.path == "0"


def test_display_stays_locked_during_ocr_miss_and_single_frame_dropout(run):
    current = run.initial().display
    run.frames += (np.zeros_like(run.frames[0]),)
    assert run.frame(5).display is current
    assert run.frame(0).display is current
    assert run.frame(0).display is current
    run.ocr(0, confidence=0.30)
    assert run.frame(0).display is current
    run.ocr(0)
    confirmed = run.frame(0)
    assert confirmed.display.display_ticket == current.display_ticket
    assert run.latency.turns["caption_held"] >= 1


def test_raw_strokes_hold_caption_through_detector_failure_then_true_blank_clears(run, monkeypatch):
    old = run.initial().display
    monkeypatch.setattr(pipeline, "locate", lambda *args: None)
    for _ in range(8):
        assert run.frame(0).display is old
    run.frames += (np.zeros_like(run.frames[0]),)
    assert run.frame(5).display is old
    assert run.frame(5).display is old
    assert run.frame(5).display is old
    assert run.frame(5).display is None
    assert run.latency.turns["caption_cleared"] == 1


def test_short_blank_then_same_verified_node_counts_unexpected_clear(run):
    run.initial()
    run.frames += (np.zeros_like(run.frames[0]),)
    for _ in range(4):
        state = run.frame(5)
    assert state.display is None
    run.frame(0)
    run.frame(0)
    run.ocr(0)
    state = run.frame(0)
    assert state.display.match.line.en == EN[0]
    assert run.latency.turns["unexpected_clear"] == 1
    assert run.latency.turns["dialogue_changed"] == 0
    assert run.latency.turns["ocr_generations"] == 3


def test_static_fifteen_seconds_with_moving_highlights_and_detector_jitter(run, monkeypatch):
    old = run.initial().display
    baseline = locate(run.frames[0])
    next_outline = locate(run.frames[1])
    original = run.frames[0]
    noise = []
    for phase in range(4):
        region = original.copy()
        region[24:28, 800 + 25 * phase : 835 + 25 * phase] = 240
        region = np.roll(region, phase - 1, axis=1)
        noise.append(region)
    run.frames += tuple(noise)
    offsets = {id(frame): i for i, frame in enumerate(noise)}

    def noisy_locate(frame, scale):
        actual = locate(frame, scale)
        if offsets[id(frame)] == 1:
            # Simulate a layout mistake that picked the wrong bands while the old
            # body's white strokes remain in the unfiltered ink map.
            return replace(next_outline, ink=baseline.ink)
        return actual

    monkeypatch.setattr(pipeline, "locate", noisy_locate)
    for i in range(150):
        state = run.frame(5 + (i // 3) % 4)
        if run.flow.job and not run.flow.job.done():
            run.ocr(0, confidence=0.3 if i % 3 == 0 else 0.99)
        assert state.display.display_ticket == old.display_ticket
        assert state.display.match.line.en == EN[0]
    assert not run.latency.predictions["attempted"]
    assert run.latency.turns["old_body_blocked"] >= 1


def test_same_speaker_outline_blocks_prediction_when_successor_changes_speaker(tmp_path):
    run = Run(tmp_path, blocks=[line(1, 1), line(2, 2, speaker=2)])
    try:
        old = run.initial().display
        run.frame(1)
        assert run.frame(1).display is old
        assert run.latency.turns["shape_conflict"] == 1
        run.ocr(1, speaker="阿星")
        assert run.frame(1).display.match.line.en == EN[1]
    finally:
        run.resolver.close()


@pytest.mark.parametrize("many", [False, True])
def test_choice_waits_even_for_one_option_and_resolves_branch_first(tmp_path, many):
    options = [{"node": 5, "text_id": 5, "blocks": [line(2, 2)]}]
    if many:
        options.append({"node": 6, "text_id": 5, "blocks": [line(3, 3)]})
    blocks = [line(1, 1), {"kind": "choice_group", "node": 2006, "options": options}, line(4, 4)]
    run = Run(tmp_path, blocks=blocks, other=[[line(1, 2)]])
    try:
        assert run.initial().story.next_kind == Kind.CHOICE
        assert not run.frame(4).result
        assert not run.frame(4).result
        assert run.ocr(4).choice_visible
        assert run.frame(4).result.match.line is None
        chosen = 2 if many else 1
        assert not run.frame(chosen).result
        assert not run.frame(chosen).result
        assert "分支首句" in run.ocr(chosen).reason
        state = run.frame(chosen)
        assert state.result.source == "ocr" and state.result.match.line.en == EN[chosen]
        assert state.story.confirmed.position.task == "1"
        assert state.story.next_kind == Kind.MERGE
        assert not run.latency.predictions["attempted"]
    finally:
        run.resolver.close()


def test_same_text_at_different_positions_needs_speaker_or_ocr_only(tmp_path):
    run = Run(tmp_path, blocks=[line(1, 1), line(2, 2)], other=[[line(1, 1, speaker=2)]])
    try:
        assert run.initial().story.confirmed is None
        match = run.resolver(Reading(TEXT[0], 0.99))
        assert match.line.en == EN[0] and match.position is None and match.needs_speaker
        named = run.resolver(Reading(TEXT[0], 0.99, "阿星"))
        assert named.position == Position("2", "10", "0")
        assert not run.frame(1).result and not run.frame(1).result
        assert not run.latency.predictions["eligible"]
    finally:
        run.resolver.close()


def test_condition_and_cycle_return_to_ocr_before_resuming(tmp_path):
    blocks = [
        line(1, 1),
        {
            "kind": "var_branch",
            "node": 3,
            "branches": [
                {
                    "node": 4,
                    "cond": "flag",
                    "blocks": [line(2, 2), {"kind": "cycle_back", "target_node": 1}],
                }
            ],
        },
    ]
    run = Run(tmp_path, blocks=blocks)
    try:
        assert run.initial().story.next_kind == Kind.CONDITION
        assert not run.frame(1).result and not run.frame(1).result
        assert run.ocr(1).position == Position("1", "10", "1/0/0")
        state = run.frame(1)
        assert state.result.source == "ocr" and state.story.next_kind == Kind.LOOP
        assert not run.frame(0).result and not run.frame(0).result
        assert run.ocr(0).position == Position("1", "10", "0")
        state = run.frame(0)
        assert state.result.source == "ocr" and state.story.next_kind == Kind.CONDITION
        assert not run.latency.predictions["attempted"]
    finally:
        run.resolver.close()


def test_visual_burst_is_bounded_and_does_not_cross_sessions(run):
    worker = Worker()
    worker.select(run.session)
    assert worker.visual_burst(run.session, 1.0)
    assert worker.burst_until == pytest.approx(1.0 + BURST_SECONDS)
    assert not worker.visual_burst(run.session, 1.0 + BURST_SECONDS + BURST_GAP / 2)
    assert worker.visual_burst(run.session, 1.01 + BURST_SECONDS + BURST_GAP)
    next_session = replace(run.session, generation=2)
    worker.select(next_session)
    assert worker.burst_until == 0 and not worker.visual_burst(run.session, 2.0)
    assert worker.visual_burst(next_session, 2.0)


def test_prediction_toggle_preserves_early_ocr_and_counts_eligible_turns(tmp_path):
    run = Run(tmp_path, predict=False)
    try:
        run.initial()
        assert not run.frame(1).result and not run.frame(1).result
        assert run.flow.ticket.timing.early_source == "visual"
        run.ocr(1)
        assert run.frame(1).result.source == "ocr"
        assert run.latency.predictions == {"eligible": 1}
    finally:
        run.resolver.close()


def test_fades_jitter_background_and_animated_outlines_do_not_trigger():
    old = strip(text=TEXT[1])
    new = strip(text=TEXT[2])
    drift = old.copy()
    drift[np.all(drift == (71, 51, 35), axis=-1)] = (55, 40, 51)
    shifted = np.roll(old, 2, axis=1)
    fade = (old.astype(np.float32) * 0.75).astype(np.uint8)
    change = VisualChange()
    change.anchor(locate(old))
    for index, frame in enumerate((old, drift, shifted, fade, None, old), start=1):
        assert change.observe(locate(frame) if frame is not None else None, index / 10) == (
            False,
            None,
        )
    assert change.observe(locate(new), 0.7) == (True, None)
    assert change.observe(locate(old), 0.72) == (False, None)
    assert change.observe(locate(new), 0.8) == (False, None)
    assert change.observe(locate(new), 0.9) == (False, None)
    change.anchor(locate(old))
    assert change.observe(locate(new), 1.0) == (True, None)
    assert change.observe(locate(new), 1.02) == (False, None)
    assert change.observe(locate(new), 1.08) == (False, 1.0)
    assert change.observe(locate(new), 1.2) == (False, None)


def test_latest_outline_can_settle_after_several_growing_prefixes(run):
    run.initial()
    run.frames += (strip(text=TEXT[1][:5]), strip(text=TEXT[1][:7]))
    assert not run.frame(5, 0.40).result
    assert not run.frame(6, 0.45).result
    assert not run.frame(1, 0.50).result
    predicted = run.frame(1, 0.60).result
    assert predicted.source == "prediction" and predicted.timing.changed_at == 0.40
    run.ocr(1)
    assert run.frame(1, 0.68).result.source == "verified"
    assert run.latency.turns["visual_unstable"] == 1


def test_refinement_keeps_one_prediction_but_requires_a_fresh_ocr_ticket(run):
    run.initial()
    run.frames += (strip(text=TEXT[1][:-2]),)
    assert not run.frame(5).result
    predicted = run.frame(5).result
    assert predicted.source == "prediction"
    updated = run.frame(1)
    assert updated.result.display_ticket == predicted.ticket
    assert updated.result.ticket.generation != predicted.ticket.generation
    run.ocr(1)
    pending = run.frame(1)
    assert pending.result.display_ticket == predicted.ticket
    assert run.flow.discarded == 1
    run.ocr(1)
    confirmed = run.frame(1)
    assert confirmed.result.source == "verified"
    assert confirmed.result.display_ticket == predicted.ticket
    assert run.latency.predictions["attempted"] == 1
    assert not run.latency.predictions["unverified"]


def test_unrelated_intermediate_shape_falls_back_and_preserves_scene(run):
    run.initial()
    assert not run.frame(1, 0.40).result
    assert not run.frame(3, 0.43).result
    assert not run.frame(3, 0.52).result
    run.ocr(3, 0.75)
    assert not run.frame(3, 0.60).result
    run.ocr(3, 0.75)
    missed = run.frame(3, 0.70)
    assert missed.story.confirmed is None and missed.story.scene == ("1", "10")
    assert run.flow.tracker.scene and not run.flow.tracker.context.trusted
    assert not run.latency.predictions["attempted"]


def test_blank_retires_prediction_once_and_cannot_restore_it(run):
    run.initial()
    run.frame(1)
    assert run.frame(1).result.source == "prediction"
    run.frames += (np.zeros_like(run.frames[1]),)
    assert not run.frame(5).result
    assert not run.frame(5).result
    assert run.latency.cancellations["text_disappeared"] == 1
    assert run.latency.turns["text_disappeared"] == 1
    run.ocr(1)
    assert not run.frame(1).result and run.flow.discarded == 1
    assert not run.frame(1).result


def test_inferred_name_is_applied_only_after_a_fresh_result_is_accepted(run):
    run.frame(0)
    run.frame(0)
    ticket = run.flow.ticket
    reading = Reading(TEXT[0], 0.99)
    hit = run.resolver(reading)
    scene = run.resolver.load_scene(hit.position)
    result = Result(
        ticket, reading, replace(hit, inferred_player="Nova"), 40, 1, ticket.timing, scene=scene
    )
    assert not run.flow.tracker.player
    run.pool.future.set_result(result)
    run.frame(0)
    assert run.flow.tracker.player == "Nova" and run.resolver.player == ""
    run.frame(1)
    run.frame(1)
    assert run.pool.context.player == "Nova"
    assert Resolver(run.path).player == ""
