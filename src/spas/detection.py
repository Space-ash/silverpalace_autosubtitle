"""Detect centred subtitle lines independently of the moving background."""

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class Region:
    mask: np.ndarray
    lines: tuple
    speaker: tuple | None = None
    rejected_rows: int = 0
    ink: np.ndarray | None = None
    incomplete: bool = False
    clipped: bool = False


@dataclass(frozen=True)
class Band:
    box: tuple
    ink: int

    @property
    def width(self):
        return self.box[2] - self.box[0]

    @property
    def height(self):
        return self.box[3] - self.box[1]

    @property
    def density(self):
        return self.ink / (self.width * self.height)


def _bands(mask, scale):
    # Connect adjacent glyphs horizontally without merging separate text rows.
    kernel = np.ones((max(1, round(3 * scale)), max(5, round(62 * scale))), np.uint8)
    merged = cv2.dilate(mask, kernel)
    contours, _ = cv2.findContours(merged, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        x, y, bw, bh = cv2.boundingRect(contour)
        if not 12 * scale <= bh <= 62 * scale:
            continue
        xx, yy, ww, hh = cv2.boundingRect(mask[y : y + bh, x : x + bw])
        x += xx
        y += yy
        count = cv2.countNonZero(mask[y : y + hh, x : x + ww])
        if count < max(14, 50 * scale**2) or count / (ww * hh) > 0.62:
            continue
        yield (x, y, x + ww, y + hh)


def split_prefix(mask, gold, box):
    """Find a gold-to-white transition even when the label contains white strokes."""
    x, y, right, bottom = box
    height = bottom - y
    yellow = gold[y:bottom, x:right]
    columns = np.count_nonzero(yellow, axis=0)
    span = max(3, round(height * 0.55))
    if len(columns) < 2 * span or columns.sum() < height * 1.4:
        return x, None
    white = mask[y:bottom, x:right]
    pale = np.count_nonzero(white, axis=0)
    support = np.convolve(columns, np.ones(span), mode="same")
    coherent = np.flatnonzero((columns >= 2) & (support >= height * 0.5))
    if not coherent.size or coherent[-1] + span >= len(columns):
        return x, None
    end = int(coherent[-1]) + 1
    # Require a sustained white glyph after the gold, with room for an
    # antialiased separator or sparse scenery between the runs.
    body = np.convolve(pale, np.ones(span), mode="valid")
    starts = np.flatnonzero(
        (body[end:] >= height * span * 0.13)
        & (np.convolve(columns, np.ones(span), mode="valid")[end:] <= height * 0.4)
    )
    if not starts.size or starts[0] > 2 * height:
        return x, None
    start = end + int(starts[0])
    onset = np.flatnonzero(pale[start:] >= max(2, height * 0.12))
    if not onset.size:
        return x, None
    body_x = start + int(onset[0])
    # Include faint leading strokes near the first dense columns.
    edge = max(end, body_x - round(height * 0.18))
    body_x = edge + int(np.flatnonzero(pale[edge : body_x + 1])[0])
    nx, ny, nw, nh = cv2.boundingRect(yellow[:, :end])
    if nh < height * 0.42:
        return x, None
    return x + body_x, (x + nx, y + ny, x + nx + nw, y + ny + nh)


def supported_start(mask, box):
    x, y, right, bottom = box
    columns = np.count_nonzero(mask[y:bottom, x:right], axis=0)
    support = np.flatnonzero(columns >= max(2, (bottom - y) * 0.16))
    return x + int(support[0]) if support.size else x


def weak_continuation(mask, primary, body_x, scale):
    """Catch a fading or clipped tail before it reaches the normal band threshold."""
    left, top, right, bottom = primary.box
    height = primary.height
    if primary.width < 7 * height:
        return False
    # Probe the expected body/label start on both adjacent baselines.
    inset = max(1, round(3 * scale))
    reach = round(2.1 * height)
    gap = max(inset, round(0.46 * height))
    for y, end in ((max(0, top - reach), top - gap), (bottom + gap, bottom + reach)):
        if end <= y:
            continue
        for anchor in {left, body_x}:
            local = mask[y:end, max(0, anchor - height) : min(right, anchor + 3 * height)]
            if not local.size:
                continue
            _, _, width, tall = cv2.boundingRect(local)
            ink = cv2.countNonZero(local)
            if (
                0.36 * height <= tall <= 1.5 * height
                and width >= 0.26 * height
                and max(8, 0.075 * height**2) <= ink <= 0.50 * width * tall
            ):
                return True
    return False


def dialogue_rows(mask, gold, boxes, scale):
    width = mask.shape[1]
    centered = max(50 * scale, width * 0.054)
    bodies, names = [], []
    for x, y, right, bottom in boxes:
        box = (x, y, right, bottom)
        ink = cv2.countNonZero(mask[y:bottom, x:right])
        if ink >= max(12, 40 * scale**2):
            bodies.append(Band(box, ink))
        elif cv2.countNonZero(gold[y:bottom, x:right]) > 40 * scale**2:
            names.append(box)

    def is_centered(box):
        return abs((box[0] + box[2] - width) / 2) <= centered

    candidates = [band for band in bodies if is_centered(band.box)]
    if not candidates:
        return [], None, 0, False
    # Prefer a band with substantial body ink and a glyph height typical of the ROI.
    primary = max(candidates, key=lambda band: min(band.height, 30 * scale) * band.ink**0.5)
    left, top, right, bottom = primary.box
    body_x, prefix = split_prefix(mask, gold, primary.box)
    if not prefix:
        body_x = supported_start(mask, primary.box)
    companions = []
    uncertain = False
    for band in bodies:
        if band is primary:
            continue
        x, y, edge, lower = band.box
        gap = max(y - bottom, top - lower)
        supported = supported_start(mask, band.box)
        aligned = (
            primary.width >= band.width
            and edge <= right + 40 * scale
            and min(abs(supported - left), abs(supported - body_x))
            <= max(primary.height, 24 * scale)
        )
        nearby = -2 * scale <= gap <= 28 * scale and (is_centered(band.box) or aligned)
        if nearby and (
            0.68 * primary.height <= band.height <= 1.45 * primary.height
            and band.width >= 0.45 * band.height
            and 0.32 * primary.density <= band.density <= 3.1 * primary.density
        ):
            companions.append(band.box)
        elif nearby and band.height >= 0.45 * primary.height and aligned:
            uncertain = True
    lines = sorted(
        [primary.box, *companions] if len(companions) == 1 else [primary.box],
        key=lambda box: box[1],
    )
    first = lines[0]
    start, prefix = (body_x, prefix) if first == primary.box else split_prefix(mask, gold, first)
    labels = [
        box
        for box in names
        if 0 <= first[1] - box[3] <= 24 * scale
        and (is_centered(box) or abs(box[0] - first[0]) <= 48 * scale)
    ]
    rejected = len({band.box for band in candidates} - set(lines))
    name = prefix or (labels[0] if len(labels) == 1 else None)
    if prefix:
        lines[0] = (start, *first[1:])
    incomplete = len(lines) == 1 and (
        uncertain or len(companions) > 1 or weak_continuation(mask, primary, body_x, scale)
    )
    return lines, name, rejected, incomplete


def white_ink(b, g, r, scale):
    low = cv2.min(b, cv2.min(g, r))
    high = cv2.max(b, cv2.max(g, r))
    # Suppress flat bright areas. Text is pale with dark stroke or shadow.
    size = max(3, round(9 * scale) | 1)
    contrast = cv2.subtract(low, cv2.erode(low, np.ones((size, size), np.uint8)))
    return (
        cv2.inRange(low, 159, 255) & cv2.inRange(high - low, 0, 57) & cv2.inRange(contrast, 48, 255)
    )


def projected_band(ink, scale):
    """Fast candidate for one connected row with clear space on both sides."""
    rows = np.flatnonzero(np.count_nonzero(ink, axis=1))
    if rows.size == 0:
        return None
    top, bottom = int(rows[0]), int(rows[-1]) + 1
    height = bottom - top
    edge = max(2, round(6 * scale))
    if (
        min(top, ink.shape[0] - bottom) < edge
        or not 15 * scale <= height <= 42 * scale
        or np.diff(rows).max(initial=0) > max(1, round(3 * scale))
    ):
        return None
    columns = np.flatnonzero(np.count_nonzero(ink[top:bottom], axis=0))
    x, right = int(columns[0]), int(columns[-1]) + 1
    if (
        min(x, ink.shape[1] - right) < edge
        or right - x < 2 * height
        or np.diff(columns).max(initial=0) > round(20 * scale)
    ):
        return None
    return x, top, right, bottom


def crop_rows(mask, gold, boxes, scale):
    lines, name, rejected, incomplete = dialogue_rows(mask, gold, boxes, scale)
    if not lines:
        return None
    selected = np.zeros_like(mask)
    body = []
    for x, y, right, bottom in lines:
        white = mask[y:bottom, x:right]
        wx, wy, ww, wh = cv2.boundingRect(white)
        body.append((x + wx, y + wy, x + wx + ww, y + wy + wh))
        selected[y:bottom, x:right] = white
    if name:
        x, y, right, bottom = name
        selected[y:bottom, x:right] = gold[y:bottom, x:right]
    clipped = any(
        x <= 1 or r >= mask.shape[1] - 1 or y == 0 or b == mask.shape[0] for x, y, r, b in body
    )
    return Region(
        selected,
        tuple(body),
        name,
        rejected,
        mask,
        incomplete or (len(body) == 1 and clipped),
        clipped,
    )


def locate(image, scale=None, *, fast_single=False, prior=None):
    scale = scale if scale is not None else image.shape[0] / 144
    b, g, r = cv2.split(image)
    mask = white_ink(b, g, r, scale)
    gold = cv2.inRange(image, (72, 155, 175), (147, 220, 239)) & cv2.inRange(
        cv2.subtract(g, b), 56, 110
    )
    # Gold names precede the body on the same baseline in game. Centre the
    # whole line first, then split the prefix at the colour boundary.
    ink = mask | gold
    if (
        fast_single
        and prior is not None
        and len(prior.lines) == 1
        and not prior.incomplete
        and (band := projected_band(ink, scale))
    ):
        candidate = crop_rows(mask, gold, (band,), scale)
        if same(prior, candidate):
            return candidate
    return crop_rows(mask, gold, _bands(ink, scale), scale)


def same(a, b):
    if (
        a is None
        or b is None
        or a.mask.shape != b.mask.shape
        or len(a.lines) != len(b.lines)
        or a.incomplete != b.incomplete
        or a.clipped != b.clipped
    ):
        return False
    delta = cv2.absdiff(a.mask, b.mask)
    area = max(1, cv2.countNonZero(a.mask), cv2.countNonZero(b.mask))
    if cv2.countNonZero(delta) > 0.115 * area:
        return translated(a, b)
    # A single changed word in an otherwise very long sentence matters.
    h, w = delta.shape
    block = max(8, round(h / 4))
    tiles = cv2.resize(delta, (max(1, w // block), 4), interpolation=cv2.INTER_AREA)
    return tiles.max() < 35 or translated(a, b)


def translated(a, b):
    """Accept small uniform detector or capture shifts with matching glyphs."""
    if (a.speaker is None) != (b.speaker is None):
        return False
    a_boxes = a.lines + ((a.speaker,) if a.speaker else ())
    b_boxes = b.lines + ((b.speaker,) if b.speaker else ())
    dx, dy = (other - original for original, other in zip(a_boxes[0][:2], b_boxes[0][:2]))
    if not (0 < max(abs(dx), abs(dy)) <= 2):
        return False
    for old, new in zip(a_boxes, b_boxes, strict=True):
        if (old[0] + dx, old[1] + dy, old[2] + dx, old[3] + dy) != new:
            return False
        x, y, right, bottom = old
        left, top, right2, bottom2 = new
        if cv2.countNonZero(
            cv2.absdiff(a.mask[y:bottom, x:right], b.mask[top:bottom2, left:right2])
        ):
            return False
    return True


def body_rows(region):
    return tuple(region.mask[y:bottom, x:right] for x, y, right, bottom in region.lines)


def retains_body(old, new, image=None, scale=1):
    """Check old body strokes at their screen positions, ignoring the gold label."""
    if old is None:
        return False
    if new is not None:
        ink = new.ink if new.ink is not None else new.mask
    elif image is not None:
        ink = white_ink(*cv2.split(image), scale)
    else:
        return False
    if old.mask.shape != ink.shape:
        return False
    for (x, y, right, bottom), glyphs in zip(old.lines, body_rows(old), strict=True):
        shift = max(2, min(5, round((bottom - y) * 0.13)))
        left, top = max(0, x - shift), max(0, y - shift)
        search = ink[top : bottom + shift, left : right + shift]
        nearby = cv2.dilate(search, np.ones((3, 3), np.uint8))
        _, _, _, (dx, dy) = cv2.minMaxLoc(cv2.matchTemplate(nearby, glyphs, cv2.TM_CCORR))
        hh, ww = glyphs.shape
        overlap = cv2.bitwise_and(glyphs, nearby[dy : dy + hh, dx : dx + ww])
        count = cv2.countNonZero(glyphs)
        if not count or cv2.countNonZero(overlap) < 0.86 * count:
            return False
        # Compare local groups too. A highlight crossing the middle of a row
        # cannot compensate for lost letters elsewhere.
        for start in range(0, ww, max(12, hh)):
            end = start + max(12, hh)
            local = cv2.countNonZero(glyphs[:, start:end])
            if local >= 12 and cv2.countNonZero(overlap[:, start:end]) < 0.58 * local:
                return False
    return True


def speaker_shape(region):
    if region and region.speaker:
        x, y, right, bottom = region.speaker
        return region.mask[y:bottom, x:right].copy()
    return None


def same_speaker(a, b):
    return (
        a is not None
        and b is not None
        and 0.86 <= a.shape[1] / b.shape[1] <= 1.16
        and 0.75 <= a.shape[0] / b.shape[0] <= 1.30
        and max(novel_ink(a, b), novel_ink(b, a)) <= 0.10
    )


def novel_ink(row, previous):
    """Fraction of ink that cannot be explained by a previous row or a slight fade."""
    height, width = row.shape
    old_height, old_width = previous.shape
    h, w = max(height, old_height) + 4, max(width, old_width) + 4
    tolerance = max(1, min(2, round(height / 24)))
    kernel = np.ones((2 * tolerance + 1,) * 2, dtype=np.uint8)
    count = max(1, cv2.countNonZero(row))
    best = 1.0
    # Align by the start, middle, and end to account for centered text changing width.
    for offset in (0, 0.5, 1):
        left = 2 + round((w - 4 - old_width) * offset)
        canvas = np.zeros((h, w), dtype=np.uint8)
        canvas[2 : 2 + old_height, left : left + old_width] = previous
        nearby = cv2.dilate(canvas, kernel)
        x = 2 + round((w - 4 - width) * offset)
        matching = cv2.bitwise_and(row, nearby[2 : 2 + height, x : x + width])
        best = min(best, 1 - cv2.countNonZero(matching) / count)
    return best


def body_changed(old, new):
    if old is None or new is None or old.mask.shape != new.mask.shape or same(old, new):
        return False
    old_rows, new_rows = body_rows(old), body_rows(new)

    def has_new_ink(rows, reference):
        return any(min(novel_ink(row, prior) for prior in reference) >= 0.15 for row in rows)

    # Both bodies need distinct glyphs. Losing a line or gaining a partial
    # wrapping row alone does not establish a different subtitle.
    return has_new_ink(new_rows, old_rows) and has_new_ink(old_rows, new_rows)


def outline_progresses(old, new):
    """An evolving subtitle retains its prior glyphs, even when recentered."""
    if old is None or new is None or old.mask.shape != new.mask.shape:
        return False
    earlier, later = body_rows(old), body_rows(new)
    if len(earlier) > len(later):
        return False
    return all(
        0.72 * a.shape[0] <= b.shape[0] <= 1.4 * a.shape[0]
        and b.shape[1] >= 0.90 * a.shape[1]
        and novel_ink(a, b) <= 0.11
        for a, b in zip(earlier, later, strict=False)
    )


class VisualChange:
    MIN_AGREEMENT = 0.075
    WINDOW = 0.65
    DROPOUT = 0.16

    def __init__(self):
        self.anchor(None)

    def anchor(self, region):
        self.reference = region
        self.candidate = self.since = None
        self.started = self.missing_at = None
        self.fired = False
        self.unstable = self.blocked = False

    def observe(self, region, captured_at, minimum_width=0):
        """Return a burst hint and the first capture time of a verified change."""
        if self.fired or self.blocked:
            return False, None
        if self.candidate is None:
            if not body_changed(self.reference, region):
                return False, None
            self.candidate, self.started, self.since = region, captured_at, captured_at
            return True, None
        if captured_at - self.started > self.WINDOW:
            self.unstable = self.blocked = True
            return False, None
        if region is None:
            self.unstable = True
            if self.missing_at is None:
                self.missing_at = captured_at
            return False, None
        agrees = same(self.candidate, region)
        if self.missing_at is not None or not agrees:
            self.unstable = True
            if (
                (self.missing_at is not None and captured_at - self.missing_at > self.DROPOUT)
                or not body_changed(self.reference, region)
                or (not agrees and not outline_progresses(self.candidate, region))
            ):
                self.blocked = True
                return False, None
            self.candidate, self.since, self.missing_at = region, captured_at, None
            return False, None
        width = sum(right - left for left, _, right, _ in region.lines)
        if captured_at - self.since >= self.MIN_AGREEMENT and width >= minimum_width:
            self.fired = True
            return False, self.started
        return False, None


STABLE_SECONDS = 0.15


class Gate:
    def __init__(self):
        self.reference = None
        self.generation = 0
        self.observations = 0
        self.attempts = 0
        self.stable_since = 0
        self.retry_at = 0

    def observe(self, region, now):
        if region is None:
            if self.reference is not None:
                self.generation += 1
            self.reference = None
            self.observations = 0
            return False
        if not same(self.reference, region):
            self.reference = region
            self.generation += 1
            self.observations = 1
            self.attempts = 0
            self.stable_since = now
            self.retry_at = now + STABLE_SECONDS
            return False
        self.observations += 1
        return self.ready(now)

    def ready(self, now):
        return self.reference is not None and self.attempts < 2 and now >= self.retry_at

    def retry_without_speculation(self):
        self.attempts = 0
        self.retry_at = self.stable_since + STABLE_SECONDS

    def sent(self):
        self.attempts += 1
        self.retry_at = float("inf")

    def retry(self, now):
        if self.attempts < 2:
            self.retry_at = now + 0.35
