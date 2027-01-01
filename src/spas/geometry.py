"""Physical desktop pixels throughout. Rectangles are half-open."""

from dataclasses import dataclass, field, replace
from math import ceil

DEFAULT_CHINESE = (0.60, 0.08, 0.86)
WIDE_CHINESE = (0.70, 0.10, 0.86)
DEFAULT_ENGLISH = (0.72, 0.065, 0.95)


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    @classmethod
    def edges(cls, left, top, right, bottom):
        return cls(left, top, right - left, bottom - top)

    def relative(self, parent):
        x, y = self.x - parent.x, self.y - parent.y
        if min(x, y) < 0 or x + self.w > parent.w or y + self.h > parent.h:
            raise ValueError("区域超出单个画面，请将窗口移入一块屏幕或切换 WGC")
        return x, y, x + self.w, y + self.h

    def region(self, width, height, center):
        w, h = round(self.w * width), round(self.h * height)
        return Rect(self.x + (self.w - w) // 2, self.y + round(self.h * center) - h // 2, w, h)

    @property
    def chinese(self):
        return self.region(*DEFAULT_CHINESE)

    @property
    def english(self):
        return self.region(*DEFAULT_ENGLISH)

    def contains(self, box):
        return (
            box.w > 0
            and box.h > 0
            and self.x <= box.x <= self.x + self.w - box.w
            and self.y <= box.y <= self.y + self.h - box.h
        )

    def safe_english(self, box, chinese, *, adjust=False, monitor=None):
        # The submitted bitmap includes all paint, even for transparent styles.
        visible = self
        if monitor:
            visible = Rect.edges(
                max(self.x, monitor.x),
                max(self.y, monitor.y),
                min(self.x + self.w, monitor.x + monitor.w),
                min(self.y + self.h, monitor.y + monitor.h),
            )
        gap = max(1, ceil(self.h * 0.005))
        below, above = chinese.y + chinese.h + gap, chinese.y - box.h - gap
        alongside = box.x + box.w + gap <= chinese.x or box.x >= chinese.x + chinese.w + gap
        if visible.contains(box) and (alongside or box.y >= below or box.y <= above):
            return box
        if adjust and box.w <= visible.w and box.h <= visible.h:
            x = min(max(box.x, visible.x), visible.x + visible.w - box.w)
            limit = visible.y + visible.h - box.h
            for y in (max(box.y, below, visible.y), min(box.y, above, limit)):
                shifted = replace(box, x=x, y=y)
                if visible.contains(shifted):
                    return shifted
        return None

    def english_avoiding(self, chinese):
        return self.safe_english(self.english, chinese, adjust=True)


@dataclass(frozen=True)
class SubtitleStyle:
    font: str = "Lato"
    size: int = 34
    color: str = "#ffffff"
    stroke: int = 2
    stroke_color: str = "#000000"
    background: int = 0
    lines: int = 2


@dataclass(frozen=True)
class Target:
    hwnd: int
    pid: int
    client: Rect
    bounds: Rect
    monitor: Rect
    device: str
    dpi: int
    # Calibration belongs to the session, not to Win32 window identity.
    roi: Rect | None = field(default=None, compare=False)
    english_roi: Rect | None = field(default=None, compare=False)
    subtitle_style: SubtitleStyle = field(default_factory=SubtitleStyle, compare=False)

    @property
    def chinese(self):
        return self.roi or self.client.chinese

    @property
    def english(self):
        return self.english_roi or self.client.english

    def window_crop(self, width, height):
        if (width, height) == (self.client.w, self.client.h):
            frame = self.client
        elif (width, height) == (self.bounds.w, self.bounds.h):
            frame = self.bounds
        else:
            raise ValueError("WGC 帧尺寸与窗口不一致，请检查 DPI 或切换后端")
        return self.chinese.relative(frame)
