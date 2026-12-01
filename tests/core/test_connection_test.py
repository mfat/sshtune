"""Connection tests: what runs, and what may not run untrusted (no network)."""
from __future__ import annotations

import os
import subprocess
import sys

import pytest

from sshtune.backend import LocalBackend
from sshtune.core import connection_test as ct
from sshtune.core import trace as t
from sshtune.core.target import parse_target
from sshtune.core.trust import TrustStore


def _backend(tmp_path, text):
    root = tmp_path / "config"
    root.write_text(text)
    return LocalBackend(root, TrustStore(tmp_path / "trust.json")), text


def test_quick_check_asks_nothing_and_changes_nothing(tmp_path):
    backend, text = _backend(tmp_path, "Host web\n")
    launch = ct.prepare(backend, text, "")
    try:
        argv = ct.quick_check_argv(launch, parse_target("alice@web:2200"))
    finally:
        launch.cleanup()
    assert argv[:3] == ["ssh", "-F", launch.config]
    for option in ("BatchMode=yes", "ControlPath=none", "ClearAllForwardings=yes",
                   "PermitLocalCommand=no"):
        assert option in argv
    assert argv[-5:] == ["-l", "alice", "-p", "2200", "web", "exit"][-5:]
    assert not any("StrictHostKeyChecking" in a or "KnownHostsFile" in a for a in argv)


def test_the_draft_copy_is_private_and_removed(tmp_path):
    backend, text = _backend(tmp_path, "Host web\n    User x\n")
    launch = ct.prepare(backend, text, "")
    assert open(launch.config).read().startswith("Host web")
    if os.name != "nt":
        assert os.stat(launch.directory).st_mode & 0o077 == 0
    assert launch.real_path(launch.config) == str(tmp_path / "config")
    launch.cleanup()
    assert not os.path.exists(launch.directory)


def test_commands_the_connection_runs_wait_for_trust(tmp_path):
    backend, text = _backend(
        tmp_path,
        "Host web\n    ProxyJump hop\n"
        "Host hop\n    ProxyCommand nc %h %p\n    KnownHostsCommand /bin/false %H\n"
        "Host local\n    PermitLocalCommand yes\n    LocalCommand echo hi\n",
    )
    ready = ct.readiness(backend, text, "", parse_target("web"), local=False)
    assert set(ready.pending) == {"nc %h %p", "/bin/false %H"} and not ready.ready
    backend.trust_commands(ready.pending)
    assert ct.readiness(backend, text, "", parse_target("web"), local=False).ready
    # LocalCommand runs only where the test lets it (the Test Terminal).
    assert ct.readiness(backend, text, "", parse_target("local"), local=False).ready
    assert ct.readiness(backend, text, "", parse_target("local"), local=True).pending == (
        "echo hi",)


def test_match_exec_is_still_asked_first(tmp_path):
    backend, text = _backend(tmp_path, 'Match exec "true"\n    User x\nHost web\n')
    ready = ct.readiness(backend, text, "", parse_target("web"), local=True)
    assert ready.pending == ("true",)


@pytest.mark.skipif(os.name == "nt", reason="the sh wrapper is POSIX")
def test_the_terminal_wrapper_logs_stderr_and_quotes_nothing(tmp_path):
    """Everything ssh writes to stderr goes to the log, whatever the log's
    name; the arguments reach the program untouched."""
    fake = tmp_path / "fake ssh"
    fake.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\necho "debug1: to stderr" >&2\n')
    fake.chmod(0o755)
    log = tmp_path / "it's a \"log\" $(touch pwned)"
    launch = ct.Launch(str(tmp_path), str(tmp_path / "config"))
    argv = ct.terminal_argv(launch, parse_target("a@b:22"), str(log), ssh=str(fake))
    out = subprocess.run(argv, capture_output=True, text=True, check=True)
    assert out.stdout.split("\n")[:3] == ["-F", str(tmp_path / "config"), "-v"]
    assert out.stderr == ""
    assert log.read_text() == "debug1: to stderr\n"
    assert not (tmp_path / "pwned").exists()


def test_the_environment_has_no_askpass(monkeypatch):
    monkeypatch.setenv("SSH_ASKPASS", "/x")
    monkeypatch.setenv("SSH_ASKPASS_REQUIRE", "force")
    env = ct.ssh_environment()
    assert "SSH_ASKPASS" not in env and "SSH_ASKPASS_REQUIRE" not in env


def test_log_lines_name_the_users_files_also_in_win32_spelling():
    """Seen on the Windows runner: Win32-OpenSSH doubles the backslashes of
    the private copy's path, so the plain replacement never matched and
    trace lines named the copy."""
    launch = ct.Launch(r"C:\T\sshtune-test-1", r"C:\T\sshtune-test-1\config",
                       {r"C:\T\sshtune-test-1\config": r"C:\Users\me\.ssh\config"})
    doubled = r"debug1: C:\\T\\sshtune-test-1\\config line 1: Applying options for web"
    assert launch.name_real_files(doubled) == \
        r"debug1: C:\\Users\\me\\.ssh\\config line 1: Applying options for web"
    plain = "debug1: Reading configuration data C:\\T\\sshtune-test-1\\config"
    assert launch.name_real_files(plain).endswith("C:\\Users\\me\\.ssh\\config")
    trace = t.parse("OpenSSH_for_Windows_9.5p2, LibreSSL 3.8.2\n" + launch.name_real_files(doubled))
    assert trace.config_applied == [(r"C:\Users\me\.ssh\config", 1, "web")]


def test_the_windows_relay_logs_stderr_and_passes_the_rest(tmp_path):
    """The Test Terminal's ssh on Windows (platform/ssh_log_relay.py): its
    stderr goes to a log that can be read while it runs, the terminal keeps
    the rest, and its exit status comes back. Runs anywhere."""
    from sshtune.platform.ssh_log_relay import relay_argv

    log = tmp_path / "ssh.log"
    child = [sys.executable, "-c",
             "import sys; print('remote output'); sys.stdout.flush(); "
             "sys.stderr.write('debug1: Authenticating to h:22 as u\\n'); sys.exit(7)"]
    result = subprocess.run(relay_argv(str(log), child), capture_output=True, text=True,
                            cwd=tmp_path, timeout=60)
    assert result.returncode == 7
    assert "remote output" in result.stdout and "debug1" not in result.stdout + result.stderr
    assert log.read_text() == "debug1: Authenticating to h:22 as u\n"
