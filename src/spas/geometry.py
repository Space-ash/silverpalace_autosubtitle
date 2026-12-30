"""Physical desktop pixels throughout. Rectangles are half-open."""

from dataclasses import dataclass, field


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
        return self.region(0.70, 0.10, 0.84)

    @property
    def english(self):
        return self.region(0.72, 0.065, 0.95)


@dataclass(frozen=True)
class Target:
    hwnd: int
    pid: int
    client: Rect
    bounds: Rect
    monitor: Rect
    device: str
    dpi: int
    # Calibration belongs to the capture session, not to Win32 window identity.
    roi: Rect | None = field(default=None, compare=False)

    @property
    def chinese(self):
        return self.roi or self.client.chinese

    def window_crop(self, width, height):
        if (width, height) == (self.client.w, self.client.h):
            frame = self.client
        elif (width, height) == (self.bounds.w, self.bounds.h):
            frame = self.bounds
        else:
            raise ValueError("WGC 帧尺寸与窗口不一致，请检查 DPI 或切换后端")
        return self.chinese.relative(frame)
