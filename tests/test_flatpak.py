"""Inside the Flatpak: host ssh, host /etc, host-visible drafts."""
from __future__ import annotations

import sys

import pytest

from sshtune.core import connection_test as ct
from sshtune.core.target import parse_target
from sshtune.platform import flatpak


def test_outside_the_flatpak_nothing_changes(monkeypatch):
    monkeypatch.setattr(flatpak, "in_flatpak", lambda: False)
    assert flatpak.host_command(["ssh", "-G", "x"]) == ["ssh", "-G", "x"]
    assert flatpak.readable("/etc/ssh/ssh_config") == "/etc/ssh/ssh_config"
    assert flatpak.launch_dir() is None


def test_inside_the_flatpak(monkeypatch, tmp_path):
    monkeypatch.setattr(flatpak, "in_flatpak", lambda: True)
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
    monkeypatch.setenv("FLATPAK_ID", "io.github.mfat.sshtune")
    assert flatpak.host_command(["ssh", "-G", "x"])[:3] == ["flatpak-spawn", "--host", "--watch-bus"]
    assert flatpak.readable("/etc/ssh/ssh_config") == "/run/host/etc/ssh/ssh_config"
    assert flatpak.readable("/home/u/.ssh/config") == "/home/u/.ssh/config"
    folder = flatpak.launch_dir()
    assert folder == str(tmp_path / "app" / "io.github.mfat.sshtune")
    assert (tmp_path / "app" / "io.github.mfat.sshtune").is_dir()


@pytest.mark.skipif(sys.platform == "win32", reason="Flatpak paths are POSIX")
def test_glob_answers_in_host_paths(monkeypatch, tmp_path):
    monkeypatch.setattr(flatpak, "in_flatpak", lambda: True)
    monkeypatch.setattr(flatpak, "_HOST_ROOT", str(tmp_path))
    (tmp_path / "etc" / "ssh" / "ssh_config.d").mkdir(parents=True)
    (tmp_path / "etc" / "ssh" / "ssh_config.d" / "a.conf").write_text("")
    assert flatpak.glob("/etc/ssh/ssh_config.d/*.conf") == ["/etc/ssh/ssh_config.d/a.conf"]


def test_quick_check_runs_on_the_host(monkeypatch, tmp_path):
    monkeypatch.setattr(flatpak, "in_flatpak", lambda: True)
    launch = ct.Launch(str(tmp_path), str(tmp_path / "config"))
    argv = ct.quick_check_argv(launch, parse_target("web"))
    assert argv[:3] == ["flatpak-spawn", "--host", "--watch-bus"] and argv[3] == "ssh"
