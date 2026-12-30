"""Sample only the physical controls used to advance dialogue."""

from time import perf_counter

import win32api
from PySide6.QtCore import Qt, QTimer
from win32con import VK_LBUTTON, VK_SPACE

ADVANCE_CONTROLS = (VK_LBUTTON, VK_SPACE, ord("F"))
SAMPLE_INTERVAL_MS = 8


class AdvanceInput:
    def __init__(self, parent, eligible, advance):
        self.eligible = eligible
        self.advance = advance
        self.held = None
        self.samples = 0
        self.timer = QTimer(parent)
        self.timer.setTimerType(Qt.PreciseTimer)
        self.timer.setInterval(SAMPLE_INTERVAL_MS)
        self.timer.timeout.connect(self.sample)

    def attach(self, enabled):
        if enabled == self.timer.isActive():
            return
        self.held = None
        if enabled:
            self.timer.start()
            self.sample()
        else:
            self.timer.stop()

    def sample(self):
        if not self.timer.isActive() or not self.eligible():
            self.held = None
            return
        at = perf_counter()
        pressed = {key for key in ADVANCE_CONTROLS if win32api.GetAsyncKeyState(key) & 0x8000}
        self.samples += 1
        previous, self.held = self.held, pressed
        # A control already held when the game becomes eligible is not a new press.
        if previous is not None and pressed - previous:
            self.advance(at)
