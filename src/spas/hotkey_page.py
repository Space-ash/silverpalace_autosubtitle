"""Edit shortcuts and inspect foreground-only registration and receipt."""

from dataclasses import replace

from PySide6.QtCore import QEvent, QKeyCombination, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .config import duplicate_shortcuts
from .shortcuts import ACTIONS, shortcut


class CaptureKey(QDialog):
    def __init__(self, parent, title):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.value = None
        self.prompt = QLabel("按下一个功能键或组合键。按 Esc 取消。", wordWrap=True)
        layout = QVBoxLayout(self)
        layout.addWidget(self.prompt)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Cancel).setText("取消")
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setFocus()

    def event(self, event):
        if event.type() == QEvent.ShortcutOverride:
            event.accept()
            return True
        if event.type() != QEvent.KeyPress:
            return super().event(event)
        try:
            key = Qt.Key(event.key())
            mod = event.modifiers()
            if key == Qt.Key_Escape and mod == Qt.NoModifier:
                self.reject()
                return True
            portable = QKeySequence(QKeyCombination(mod, key)).toString(QKeySequence.PortableText)
            self.value = shortcut(portable)
            if not self.value:
                raise ValueError("empty key")
        except (TypeError, ValueError):
            self.prompt.setText("使用单个 F1～F24，或修饰键加字母、数字、功能键或常用导航键。")
        else:
            self.accept()
        return True


class HotkeyPage(QWidget):
    def __init__(self, preferences, defaults, service, apply):
        super().__init__()
        self.baseline = self.draft = preferences
        self.defaults = defaults
        self.service = service
        self.apply = apply
        self.message = ""
        self.clear = set()
        self.bindings = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        bindings = QGridLayout()
        for index, (action, (_, title, _)) in enumerate(ACTIONS.items()):
            caption = QLabel(title, wordWrap=True)
            binding = QPushButton()
            binding.setToolTip(f"录入{title}的快捷键")
            binding.clicked.connect(lambda _, selected=action: self.capture(selected))
            clear = QPushButton("清除")
            clear.clicked.connect(lambda _, selected=action: self.edit(selected, ""))
            self.bindings[action] = (binding, clear)
            bindings.addWidget(caption, index, 0)
            bindings.addWidget(binding, index, 1)
            bindings.addWidget(clear, index, 2)
        layout.addLayout(bindings)
        actions = QHBoxLayout()
        self.save = QPushButton("应用")
        self.save.setObjectName("primary")
        self.save.clicked.connect(self.commit)
        self.cancel = QPushButton("取消草稿")
        self.cancel.clicked.connect(self.discard)
        self.restore = QPushButton("恢复默认")
        self.restore.clicked.connect(self.restore_defaults)
        for button in (self.save, self.cancel, self.restore):
            actions.addWidget(button)
        actions.addStretch()
        layout.addLayout(actions)
        self.status = QLabel(wordWrap=True)
        layout.addWidget(self.status)
        self.refresh()

    def capture(self, action):
        dialog = CaptureKey(self, ACTIONS[action][1])
        if dialog.exec() == QDialog.Accepted and dialog.value is not None:
            self.edit(action, dialog.value)

    def edit(self, action, value):
        field = ACTIONS[action][0]
        self.message = ""
        self.clear.discard(field)
        self.draft = replace(self.draft, **{field: value})
        self.refresh()

    def restore_defaults(self):
        values = {field: getattr(self.defaults, field) for field, _, _ in ACTIONS.values()}
        self.draft = replace(self.draft, **values)
        self.clear.update(values)
        self.message = ""
        self.refresh()

    def commit(self):
        if not duplicate_shortcuts(self.draft):
            error = self.apply(self.draft, self.clear)
            if error:
                self.message = error
            else:
                self.baseline = self.draft
                self.clear.clear()
                self.message = "快捷键设置已保存。"
            self.refresh()

    def reset(self, preferences):
        self.baseline = preferences
        self.discard()

    def discard(self):
        self.draft = self.baseline
        self.message = ""
        self.clear.clear()
        self.refresh()

    def refresh(self):
        values = self.draft.shortcuts()
        dirty = self.draft != self.baseline or bool(self.clear)
        duplicates = duplicate_shortcuts(self.draft)
        for action, (binding, clear) in self.bindings.items():
            binding.setText(values[action] or "录入…")
            clear.setEnabled(bool(values[action]))
        self.save.setEnabled(dirty and not duplicates)
        self.cancel.setEnabled(dirty)
        if duplicates:
            status = "组合键重复。每个动作须使用不同的键。"
        elif self.message:
            status = self.message
        elif self.service.hotkey_errors:
            status = "；".join(map(str, self.service.hotkey_errors)) + "。请更换组合键。"
        elif self.service.hotkeys.enabled:
            status = "游戏前台 · 已注册 " + " / ".join(
                value
                for action, value in values.items()
                if action in self.service.hotkeys.registered
            )
        else:
            status = "生效的设置将在所选游戏进入前台时注册。"
        self.status.setText(status)


class HotkeyTestControls(QWidget):
    def __init__(self, service, identity, connected, shortcuts):
        super().__init__()
        self.service = service
        self.identity = identity
        self.connected = connected
        self.shortcuts = shortcuts
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 8, 0, 0)
        test = QHBoxLayout()
        self.action = QComboBox()
        for action, (_, title, _) in ACTIONS.items():
            self.action.addItem(title, action)
        self.action.currentIndexChanged.connect(self.refresh)
        self.start = QPushButton("测试快捷键")
        self.start.clicked.connect(self.test)
        test.addWidget(self.action, 1)
        test.addWidget(self.start)
        layout.addLayout(test)
        self.test_help = QLabel("选择游戏主窗口。测试只计数，返回面板可查看结果。", wordWrap=True)
        self.test_help.setObjectName("hint")
        layout.addWidget(self.test_help)
        self.report = QLabel(wordWrap=True)
        self.report.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.report)
        self.refresh()

    def test(self):
        if self.service.hotkey_test:
            self.service.end_hotkey_test()
        else:
            action = self.action.currentData()
            self.service.start_hotkey_test(self.identity(), action, self.shortcuts()[action])
        self.refresh()

    def refresh(self):
        running = self.service.hotkey_test is not None
        self.action.setEnabled(not running)
        self.start.setText("结束测试" if running else "测试快捷键")
        self.start.setEnabled(
            running or (self.connected() and bool(self.shortcuts().get(self.action.currentData())))
        )
        self.report.setText(self.service.hotkey_report)
