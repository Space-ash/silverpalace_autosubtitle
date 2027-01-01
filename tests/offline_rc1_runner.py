"""Start source QA with isolated app data and fail-closed native I/O guards."""

import os
import runpy
import socket
import sys
from pathlib import Path


def blocked(*_args, **_kwargs):
    raise AssertionError("External I/O is disabled in RC.1 source QA")


def guard():
    root = Path(os.environ["SPAS_QA_GROUP"]).resolve(strict=True)
    assert (root.parent / ".spas-offline-qa").is_file()
    assert Path(os.environ["LOCALAPPDATA"]).resolve() == root / "local"
    assert os.environ["QT_QPA_PLATFORM"] == "offscreen"
    assert os.environ["SPAS_SUBTITLE_TRACE"] == "0"
    socket.getaddrinfo = blocked
    socket.create_connection = blocked
    socket.socket.connect = socket.socket.connect_ex = blocked
    socket.socket.sendto = blocked
    socket.socket.send = socket.socket.sendall = blocked

    from spas import app, application_updates, capture, controls, game, overlay, service, worker

    application_updates.QNetworkAccessManager.get = blocked
    app.list_windows = list
    app.window_exists = lambda _: False
    game.list_windows = list
    game.foreground = service.foreground = worker.foreground = lambda _: None
    capture.open_backend = worker.open_backend = blocked
    controls.user32.RegisterHotKey = controls.user32.UnregisterHotKey = blocked
    overlay.gui.CreateWindowEx = overlay.gui.SetWindowPos = overlay.gui.ShowWindow = blocked
    return root


if __name__ == "__main__":
    folder = guard()
    mode, *args = sys.argv[1:]
    if mode == "pytest":
        import pytest

        sys.exit(
            pytest.main(["-p", "no:cacheprovider", "--basetemp", str(folder / "pytest"), *args])
        )
    if mode in ("benchmark_panel", "benchmark_latency", "benchmark_phase2b", "offline_rc1_soak"):
        script = Path(__file__).with_name(f"{mode}.py")
        sys.argv = [str(script), *args]
        runpy.run_path(str(script), run_name="__main__")
    else:
        sys.exit(f"Unknown QA mode: {mode}")
