"""OCR reads only the recognised line boxes. No database or fuzzy matching here."""

from dataclasses import dataclass

import cv2

from .ocr import engine


@dataclass(frozen=True)
class Reading:
    text: str
    confidence: float
    speaker: str = ""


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

    rows = [read(box) for box in region.lines]
    speaker = ""
    if with_name and region.speaker:
        name, conf = read(region.speaker)
        if conf >= 0.9:
            speaker = name
    return Reading("".join(t for t, _ in rows), min(float(s) for _, s in rows), speaker)
