"""The installer's one-time request to open the in-app tutorial."""

import os
from pathlib import Path

TUTORIAL_REQUEST = "tutorial.request"


def data_root():
    return Path(os.environ["LOCALAPPDATA"]) / "SilverPalaceAutoSubtitle"


def request_tutorial():
    root = data_root()
    root.mkdir(parents=True, exist_ok=True)
    (root / TUTORIAL_REQUEST).touch()
