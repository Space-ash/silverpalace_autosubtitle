"""Detect centred subtitle lines independently of the moving background."""

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class Region:
    mask: np.ndarray
    lines: tuple
    speaker: tuple | None = None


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


def locate(image, scale=None):
    h, w = image.shape[:2]
    scale = scale if scale is not None else h / 144
    b, g, r = cv2.split(image)
    low = cv2.min(b, cv2.min(g, r))
    high = cv2.max(b, cv2.max(g, r))
    # Suppress flat bright areas. Text is pale with dark stroke or shadow.
    size = max(3, round(9 * scale) | 1)
    contrast = cv2.subtract(low, cv2.erode(low, np.ones((size, size), np.uint8)))
    mask = (
        cv2.inRange(low, 159, 255) & cv2.inRange(high - low, 0, 57) & cv2.inRange(contrast, 48, 255)
    )
    gold = cv2.inRange(image, (72, 155, 175), (147, 220, 239)) & cv2.inRange(
        cv2.subtract(g, b), 56, 110
    )
    # Gold names precede the body on the same baseline in game. Centre the
    # whole line first, then split the prefix at the colour boundary.
    bands = sorted(_bands(mask | gold, scale), key=lambda box: box[1])
    lines = [
        band for band in bands if abs((band[0] + band[2] - w) / 2) <= max(50 * scale, w * 0.054)
    ]
    if not lines or len(lines) > 2:
        return None
    # A wrapped continuation can be much shorter than the first row, and is
    # aligned to the name or body start. Do not require it to be centred.
    left, top, right, bottom = lines[0]
    if len(lines) == 1 and right - left > w * 0.38:
        offset = cv2.boundingRect(mask[top:bottom, left:right])[0]
        continuations = [
            b
            for b in bands
            if b[1] > bottom
            and b[1] - bottom <= 28 * scale
            and b[2] <= right + 40 * scale
            and min(abs(b[0] - left), abs(b[0] - left - offset)) <= 48 * scale
            and 0.55 * (bottom - top) <= b[3] - b[1] <= 1.45 * (bottom - top)
        ]
        if len(continuations) == 1:
            lines.extend(continuations)
    selected = np.zeros_like(mask)
    body = []
    name = None
    for x, y, right, bottom in lines:
        white = mask[y:bottom, x:right]
        yellow = gold[y:bottom, x:right]
        wx, wy, ww, wh = cv2.boundingRect(white)
        if cv2.countNonZero(white) < max(12, 40 * scale**2):
            if not body:
                name = (x, y, right, bottom)
            continue
        if not body and wx > 15 * scale and cv2.countNonZero(yellow[:, :wx]) > 40 * scale**2:
            nx, ny, nw, nh = cv2.boundingRect(yellow[:, :wx])
            name = (x + nx, y + ny, x + nx + nw, y + ny + nh)
        body.append((x + wx, y + wy, x + wx + ww, y + wy + wh))
        selected[y:bottom, x:right] = white
    if name:
        x, y, right, bottom = name
        selected[y:bottom, x:right] = gold[y:bottom, x:right]
    return Region(selected, tuple(body), name) if body else None


def same(a, b):
    if a is None or b is None or a.mask.shape != b.mask.shape or len(a.lines) != len(b.lines):
        return False
    delta = cv2.absdiff(a.mask, b.mask)
    area = max(1, cv2.countNonZero(a.mask), cv2.countNonZero(b.mask))
    if cv2.countNonZero(delta) > 0.115 * area:
        return False
    # A single changed word in an otherwise very long sentence matters.
    h, w = delta.shape
    block = max(8, round(h / 4))
    tiles = cv2.resize(delta, (max(1, w // block), 4), interpolation=cv2.INTER_AREA)
    return tiles.max() < 35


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
