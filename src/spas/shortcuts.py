"""Portable shortcut names and their Win32 virtual-key values."""

from enum import IntEnum


class Action(IntEnum):
    PAUSE = 1
    HIDE = 2
    RECOGNIZE = 3


ACTIONS = {
    Action.PAUSE: ("pause_key", "暂停或继续字幕", "Ctrl+Shift+P"),
    Action.HIDE: ("hide_key", "隐藏或显示字幕", "Ctrl+Shift+H"),
    Action.RECOGNIZE: ("recognize_key", "立即重新识别", "Ctrl+Shift+R"),
}
MODIFIERS = {"Ctrl": 2, "Alt": 1, "Shift": 4, "Meta": 8}
FUNCTIONS = {f"F{i}": 0x6F + i for i in range(1, 25)}
KEYS = {
    **FUNCTIONS,
    **{chr(i): i for i in (*range(48, 58), *range(65, 91))},
    "Space": 0x20,
    "Tab": 0x09,
    "Backspace": 0x08,
    "Delete": 0x2E,
    "Insert": 0x2D,
    "Home": 0x24,
    "End": 0x23,
    "PgUp": 0x21,
    "PgDown": 0x22,
    "Left": 0x25,
    "Up": 0x26,
    "Right": 0x27,
    "Down": 0x28,
    "Return": 0x0D,
    "Enter": 0x0D,
    "Esc": 0x1B,
}


def shortcut(value):
    if value == "":
        return value
    if not isinstance(value, str):
        raise TypeError(value)
    parts = value.split("+")
    modifiers, key = parts[:-1], parts[-1]
    if key not in KEYS or (not modifiers and key not in FUNCTIONS):
        raise ValueError(value)
    if len(set(modifiers)) != len(modifiers) or set(modifiers) - MODIFIERS.keys():
        raise ValueError(value)
    if key == "Enter":
        key = "Return"
    return "+".join([*(mod for mod in MODIFIERS if mod in modifiers), key])


def native_binding(value):
    *modifiers, key = shortcut(value).split("+")
    return sum(MODIFIERS[mod] for mod in modifiers), KEYS[key]
