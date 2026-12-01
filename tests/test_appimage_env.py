"""The AppImage's environment stays away from ssh."""
from __future__ import annotations

from sshtune.core import connection_test as ct
from sshtune.platform.appimage_env import host_environment


def test_outside_the_appimage_nothing_changes():
    env = {"PATH": "/usr/bin", "GI_TYPELIB_PATH": "/opt/x"}
    assert host_environment(env) == env


def test_apprun_changes_are_undone():
    env = {
        "PATH": "/usr/bin",
        "APPDIR": "/tmp/.mount_x",
        "GI_TYPELIB_PATH": "/tmp/.mount_x/usr/lib/girepository-1.0",
        "XDG_DATA_DIRS": "/tmp/.mount_x/usr/share:/usr/share",
        "SSHTUNE_APPIMAGE_VARS": "APPDIR GI_TYPELIB_PATH XDG_DATA_DIRS",
        "SSHTUNE_APPIMAGE_HOST_XDG_DATA_DIRS": "/usr/share",
    }
    assert host_environment(env) == {"PATH": "/usr/bin", "XDG_DATA_DIRS": "/usr/share"}


def test_ssh_gets_the_host_environment(monkeypatch):
    monkeypatch.setenv("APPDIR", "/tmp/.mount_x")
    monkeypatch.setenv("GI_TYPELIB_PATH", "/tmp/.mount_x/usr/lib/girepository-1.0")
    monkeypatch.setenv("SSHTUNE_APPIMAGE_VARS", "APPDIR GI_TYPELIB_PATH")
    env = ct.ssh_environment()
    assert "GI_TYPELIB_PATH" not in env and "APPDIR" not in env
    assert not any(key.startswith("SSHTUNE_APPIMAGE") for key in env)
