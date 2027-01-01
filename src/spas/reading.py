"""OCR reads only the recognised line boxes. No database or fuzzy matching here."""

from dataclasses import dataclass

import cv2

from .model import normalize
from .ocr import engine


@dataclass(frozen=True)
class Row:
    box: tuple
    text: str
    confidence: float

    @property
    def width(self):
        return self.box[2] - self.box[0]

    @property
    def height(self):
        return self.box[3] - self.box[1]


@dataclass(frozen=True)
class Reading:
    text: str
    confidence: float
    speaker: str = ""
    rows: tuple[Row, ...] = ()
    noise_removed: bool = False

    def without_noise(self):
        if len(self.rows) != 2:
            return None
        suspect, body = sorted(self.rows, key=lambda row: row.confidence)
        key = normalize(suspect.text)
        plausible_tail = (
            suspect.box[1] > body.box[1]
            and abs(suspect.box[0] - body.box[0]) <= 1.55 * body.height
            and suspect.height >= 0.68 * body.height
        )
        if (
            not plausible_tail
            and suspect.confidence < 0.55
            and body.confidence >= 0.90
            and len(key) <= 2
            and suspect.width <= max(1.8 * body.height, body.width * 0.12)
            and (suspect.height < 0.85 * body.height or key.isascii())
        ):
            return Reading(body.text, body.confidence, self.speaker, self.rows, noise_removed=True)
        return None


def read_region(image, region, *, enhance=False, with_name=True):
    def read(box):
        x, y, r, b = box
        margin = max(2, round((b - y) * 0.23))
        part = image[max(0, y - margin) : b + margin, max(0, x - margin) : r + margin]
        if enhance and box != region.speaker:
            # A second pass on white strokes suppresses low-contrast scenery.
            gray = cv2.cvtColor(part, cv2.COLOR_BGR2GRAY)
            part = cv2.cvtColor(
                cv2.convertScaleAbs(cv2.subtract(gray, 126), alpha=2.25), cv2.COLOR_GRAY2BGR
            )
        part = cv2.copyMakeBorder(part, 1, 1, 4, 4, cv2.BORDER_REPLICATE)
        rows, _ = engine()(part, use_det=False, use_cls=False)
        return rows[0] if rows else ("", 0.0)

    def body_row(box):
        text, score = read(box)
        return Row(box, text, float(score))

    rows = tuple(body_row(box) for box in region.lines)
    speaker = ""
    if with_name and region.speaker:
        name, conf = read(region.speaker)
        if conf >= 0.9:
            speaker = name
    return Reading(
        "".join(row.text for row in rows), min(row.confidence for row in rows), speaker, rows
    )
