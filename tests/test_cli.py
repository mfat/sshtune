"""``sshtune check``: exit codes, trust, and no GTK."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src"


def _check(tmp_path, *args):
    env = dict(os.environ, PYTHONPATH=str(SRC), XDG_CONFIG_HOME=str(tmp_path / "xdg"))
    return subprocess.run(
        [sys.executable, "-m", "sshtune", "check", *args],
        capture_output=True, text=True, env=env, timeout=60,
    )


def test_values_and_sources(tmp_path):
    config = tmp_path / "config"
    config.write_text("Host web\n    HostName 10.0.0.5\n    User deploy\n")
    result = _check(tmp_path, "-F", str(config), "web", "--json")
    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)
    assert dict(data["values"])["hostname"] == "10.0.0.5"
    assert data["sources"]["user"]["line"] == 3


def test_untrusted_commands_stop_the_check_until_allowed(tmp_path):
    marker = tmp_path / "ran"
    config = tmp_path / "config"
    config.write_text(f'Match exec "touch {marker}"\n    User x\n')
    first = _check(tmp_path, "-F", str(config), "web")
    assert first.returncode == 3 and f"touch {marker}" in first.stderr
    assert not marker.exists()
    allowed = _check(tmp_path, "-F", str(config), "web",
                     "--allow-exec", f"touch {marker}", "--trust")
    assert allowed.returncode == 0 and marker.exists()
    marker.unlink()
    remembered = _check(tmp_path, "-F", str(config), "web")
    assert remembered.returncode == 0 and marker.exists()


def test_a_rejected_configuration(tmp_path):
    config = tmp_path / "config"
    config.write_text("Host x\n    Bogus 1\n")
    result = _check(tmp_path, "-F", str(config), "x")
    assert result.returncode == 2 and ":2:" in result.stderr


def test_check_never_loads_gtk(tmp_path):
    config = tmp_path / "config"
    config.write_text("Host x\n")
    code = (
        "import sys; from sshtune.cli import main; main(['-F', sys.argv[1], 'x']); "
        "print([m for m in sys.modules if m == 'gi' or m.startswith('gi.')])"
    )
    env = dict(os.environ, PYTHONPATH=str(SRC), XDG_CONFIG_HOME=str(tmp_path / "xdg"))
    result = subprocess.run([sys.executable, "-c", code, str(config)],
                            capture_output=True, text=True, env=env, timeout=60)
    assert result.stdout.strip().splitlines()[-1] == "[]"
