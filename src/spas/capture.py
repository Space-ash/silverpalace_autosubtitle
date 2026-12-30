"""Backend instances belong to the capture worker. Only return the Chinese ROI in BGR."""

import sys
from threading import Lock
from time import perf_counter

import numpy as np

from .game import foreground

BACKENDS = ("WGC · 窗口 HWND", "DXGI · 显示器", "BitBlt · 显示器")


class WGC:
    def __init__(self, target):
        from windows_capture import WindowsCapture

        build = sys.getwindowsversion().build
        if build < 18362:
            raise RuntimeError("WGC 按窗口采集需要 Windows 10 1903 或更高版本")
        self.lock = Lock()
        self.latest = None
        self.frame_at = None
        self.closed = False
        self.capture = WindowsCapture(
            window_hwnd=target.hwnd,
            cursor_capture=False if build >= 19041 else None,
            minimum_update_interval=90 if build >= 26100 else None,
        )

        @self.capture.event
        def on_frame_arrived(frame, control):
            arrived_at = perf_counter()
            try:
                x, y, r, b = target.window_crop(frame.width, frame.height)
                value = frame.frame_buffer[y:b, x:r, :3].copy()
            except (ValueError, IndexError, MemoryError) as exc:
                value = ValueError(str(exc))
            with self.lock:
                self.latest = (value, arrived_at)

        @self.capture.event
        def on_closed():
            self.closed = True

        self.control = self.capture.start_free_threaded()

    def read(self):
        if self.closed or self.control.is_finished():
            raise RuntimeError("WGC 会话已关闭")
        with self.lock:
            latest, self.latest = self.latest, None
        if latest is None:
            return None
        image, self.frame_at = latest
        if isinstance(image, Exception):
            raise image
        return image

    def close(self):
        if not self.control.is_finished():
            self.control.stop()
        self.capture.frame_handler = self.capture.closed_handler = None


class DXGI:
    def __init__(self, target):
        import dxcam

        self.region = target.chinese.relative(target.monitor)
        # DXcam 0.3 indexes outputs per adapter, unlike EnumDisplayMonitors.
        # Use its pinned factory's device names and refuse an unknown mapping.
        for adapter, outputs in enumerate(getattr(dxcam, "__factory").outputs):
            for index, output in enumerate(outputs):
                output.update_desc()
                if output.devicename == target.device:
                    self.camera = dxcam.create(
                        device_idx=adapter, output_idx=index, output_color="BGR", backend="dxgi"
                    )
                    return
        raise RuntimeError("找不到对应的 DXGI 输出，请重新启动工具或使用 WGC")

    def read(self):
        return self.camera.grab(region=self.region, new_frame_only=True)

    def close(self):
        self.camera.release()


class BitBlt:
    def __init__(self, target):
        import mss

        box = target.chinese
        box.relative(target.monitor)
        self.region = {"left": box.x, "top": box.y, "width": box.w, "height": box.h}
        self.session = mss.MSS()

    def read(self):
        return np.asarray(self.session.grab(self.region))[:, :, :3].copy()

    def close(self):
        self.session.close()


def open_backend(index, target):
    if foreground((target.hwnd, target.pid)) != target:
        raise RuntimeError("窗口已变化")
    return (WGC, DXGI, BitBlt)[index](target)
