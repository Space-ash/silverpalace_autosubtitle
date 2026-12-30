"""Lazy CPU-only single-image recognition, called from a single worker thread."""

from functools import lru_cache
from pathlib import Path

import numpy as np

from .matcher import lookup


@lru_cache(maxsize=1)
def engine():
    from rapidocr_onnxruntime import RapidOCR

    return RapidOCR(intra_op_num_threads=2, inter_op_num_threads=1, use_cls=False)


def recognize(image):
    if isinstance(image, Path):
        import cv2

        image = cv2.imdecode(np.fromfile(image, dtype=np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            raise ValueError("图片解码失败")
    rows, _ = engine()(image, use_cls=False)
    rows = rows or []
    text = "".join(row[1] for row in rows)
    score = min((float(row[2]) for row in rows), default=0)
    line, reason = lookup(text, score)
    return text, score, line, reason


def sample_image(text="今晚的月亮很美"):
    from PIL import Image, ImageDraw, ImageFont

    image = Image.new("RGB", (1080, 128), "#14202e")
    font = ImageFont.truetype("msyh.ttc", 44)
    ImageDraw.Draw(image).text(
        (540, 64), text, anchor="mm", font=font, fill="white", stroke_width=2, stroke_fill="black"
    )
    return np.asarray(image)[:, :, ::-1].copy()
