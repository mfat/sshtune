"""Real-GTK tests of the window. Skipped unless SSHTUNE_GUI_TESTS=1; run
them with scripts/run-gui-tests.sh (private Xvfb display, scratch settings,
never the desktop session)."""
from __future__ import annotations

import os
import time

import pytest

if os.environ.get("SSHTUNE_GUI_TESTS") != "1":
    collect_ignore_glob = ["test_*.py"]


@pytest.fixture
def gtk_app(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Adw

    Adw.init()
    from sshtune.app import SshtuneApplication

    app = SshtuneApplication([])
    app.register(None)          # runs startup: actions, settings, icons
    yield app
    for window in list(app.get_windows()):
        window._closing = True
        window.destroy()


def _pump(seconds: float) -> None:
    from gi.repository import GLib

    end = time.monotonic() + seconds
    context = GLib.MainContext.default()
    while time.monotonic() < end:
        context.iteration(False)
        time.sleep(0.01)


def _wait(condition, seconds: float = 15) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        _pump(0.05)
    return False


@pytest.fixture
def pump():
    return _pump


@pytest.fixture
def wait():
    return _wait
