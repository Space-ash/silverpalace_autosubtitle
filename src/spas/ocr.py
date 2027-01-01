"""Lazy CPU-only single-image recognition, called from a single worker thread."""

from functools import lru_cache
from pathlib import Path

import numpy as np


@lru_cache(maxsize=1)
def engine():
    from rapidocr_onnxruntime import RapidOCR

    # Input is a cropped subtitle line. Scaling its short side to 736 would
    # expand a 1440p dialogue strip to several thousand pixels in width.
    return RapidOCR(
        intra_op_num_threads=2,
        inter_op_num_threads=1,
        use_cls=False,
        det_limit_type="max",
        det_limit_side_len=1280,
        width_height_ratio=-1,
    )


def recognize(image, *, crop=None):
    if isinstance(image, Path):
        import cv2

        image = cv2.imdecode(np.fromfile(image, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("图片解码失败")
    if crop is not None:
        from .detection import locate
        from .geometry import Rect
        from .reading import read_region

        height, width = image.shape[:2]
        box = crop(Rect(0, 0, width, height))
        strip = image[box.y : box.y + box.h, box.x : box.x + box.w]
        region = locate(strip, height / 1440)
        if region is None or region.incomplete:
            return "", 0
        reading = read_region(strip, region, with_name=False)
        return reading.text, reading.confidence
    rows, _ = engine()(image, use_cls=False)
    rows = rows or []
    text = "".join(row[1] for row in rows)
    score = min((float(row[2]) for row in rows), default=0)
    return text, score


def warmup():
    # Exercise the same recognition-only ONNX path as the listener.
    engine()(np.zeros((48, 320, 3), dtype=np.uint8), use_det=False, use_cls=False)


def sample_image(text="今晚的月亮很美"):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1080, 128), "#14202e")
    font = ImageFont.truetype("msyh.ttc", 44)
    ImageDraw.Draw(image).text(
        (540, 64), text, anchor="mm", font=font, fill="white", stroke_width=2, stroke_fill="black"
    )
    return np.asarray(image)[:, :, ::-1].copy()
