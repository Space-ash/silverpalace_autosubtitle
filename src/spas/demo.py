"""Standalone synthetic dialogue window (no game or network required)."""

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QApplication, QWidget


class Demo(QWidget):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("SPAS · 自建对话窗口")
        self.resize(1100, 640)
        self.line = self.clicks = 0
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.advance)
        self.timer.start(1800)

    def advance(self):
        self.line += 1
        self.update()

    def mousePressEvent(self, event):
        self.clicks += 1
        self.advance()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
        elif event.key() == Qt.Key_F11:
            self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#102031"))
        painter.setPen(QColor("#afc4d8"))
        font = QFont("Microsoft YaHei UI")
        font.setPixelSize(17)
        painter.setFont(font)
        painter.drawText(
            self.rect(),
            Qt.AlignCenter,
            f"自建对话   /   已点击 {self.clicks} 次   /   F11 无边框   /   Esc 退出",
        )
        painter.setPen(Qt.white)
        font.setPixelSize(max(16, round(self.height() / 32)))
        painter.setFont(font)
        painter.drawText(
            0,
            round(self.height() * 0.79),
            self.width(),
            round(self.height() * 0.1),
            Qt.AlignCenter,
            ("今晚的月亮很美", "我们明天再见")[self.line % 2],
        )
        painter.end()


if __name__ == "__main__":
    app = QApplication(sys.argv)
    demo = Demo()
    demo.show()
    sys.exit(app.exec())
