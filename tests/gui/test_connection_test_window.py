"""Quick Check and Test Terminal windows (real GTK). The rig cases need
the auth rig (SSHTUNE_RIG=1) and the terminal ones gtkghostty."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from sshtune.platform.windows.acl import restrict_to_current_user

from sshtune.core.target import parse_target

RIG = Path(os.environ.get("SSHTUNE_RIG_DIR", Path.home() / "sshpilot-authrig"))
#: scripts/local-sshd-rig.py logs in as the user running it.
RIG_USER = os.environ.get("SSHTUNE_RIG_USER", "pilot")
#: ... and may sit on other ports (--port-offset) beside the real rig.
PORT_OFFSET = int(os.environ.get("SSHTUNE_RIG_PORT_OFFSET", "0"))
needs_rig = pytest.mark.skipif(
    os.environ.get("SSHTUNE_RIG") != "1" or not (RIG / "keys").is_dir(),
    reason="needs the auth rig: SSHTUNE_RIG=1",
)


def _terminal_available():
    from sshtune.gtk.terminal_support import terminal_module

    return terminal_module() is not None


@pytest.fixture
def open_root(gtk_app, wait):
    def open_(root):
        window = gtk_app.open_root(str(root))
        assert wait(lambda: window._loaded)
        return window
    return open_


def _test(editor, app, mode, host):
    from sshtune.gtk.connection_test_window import ConnectionTestWindow

    window = ConnectionTestWindow(
        editor, mode, parse_target(host), lambda: (editor.editor.text, editor._file))
    window.set_application(app)
    window.present()
    window.start()
    return window


def test_a_proxycommand_waits_for_trust(gtk_app, tmp_path, open_root, wait):
    root = tmp_path / "config"
    root.write_text("Host web\n    HostName 127.0.0.1\n    ProxyCommand nc %h %p\n")
    editor = open_root(root)
    window = _test(editor, gtk_app, "quick", "web")
    assert wait(lambda: window.banner.get_revealed())
    assert "nc %h %p" in window.banner.get_title()
    assert not window._running and window._launch is None


@pytest.mark.parametrize("mode", ["quick", "terminal"])
def test_jump_hosts_not_all_checked_never_start(gtk_app, tmp_path, open_root, wait, mode):
    """A route too long to inspect, or one that loops, is never run, even
    with every command seen trusted (#13)."""
    from sshtune.core import connection_test as ct

    if mode == "terminal" and not _terminal_available():
        pytest.skip("needs gtkghostty")
    marker = tmp_path / "ran"
    hosts = ["web"] + [f"j{n}" for n in range(1, ct.MAX_JUMP_HOSTS + 2)]
    long_route = "".join(f"Host {a}\n    ProxyJump {b}\n" for a, b in zip(hosts, hosts[1:]))
    long_route += f"Host {hosts[-1]}\n    ProxyCommand touch {marker}\n"
    loop = "Host web\n    ProxyJump a\nHost a\n    ProxyJump b\nHost b\n    ProxyJump web\n"
    for text, words in ((long_route, "more than"), (loop, "lead back")):
        root = tmp_path / "config"
        root.write_text(text)
        editor = open_root(root)
        editor._client.trust_commands([f"touch {marker}"])
        window = _test(editor, gtk_app, mode, "web")
        assert wait(lambda: window.banner.get_revealed())
        assert words in window.banner.get_title()
        assert not window._running and window._launch is None and not marker.exists()
        window.destroy()
        editor._closing = True
        editor.destroy()


@pytest.mark.parametrize("mode", ["quick", "terminal"])
def test_a_file_changed_after_the_check_runs_nothing_new(gtk_app, tmp_path, open_root, wait,
                                                         pump, monkeypatch, mode):
    """An included file that changes between the check and the launch
    adds nothing to what ssh runs: the launch reads the copy that was
    checked (#12). The connection itself is refused (port 1)."""
    if os.name == "nt":
        pytest.skip("touch")
    if mode == "terminal" and not _terminal_available():
        pytest.skip("needs gtkghostty")
    marker = tmp_path / "ran"
    inc = tmp_path / "inc.conf"
    inc.write_text("Host web\n    HostName 127.0.0.1\n    Port 1\n    ConnectTimeout 2\n")
    inc.chmod(0o644)
    root = tmp_path / "config"
    root.write_text(f"Include {inc}\n")
    editor = open_root(root)
    backend = editor._client
    real = backend.evaluate_ssh_config_draft

    def evaluate_then_change(request, channel="editor", snapshot=None, **kwargs):
        answer = real(request, channel, snapshot, **kwargs)
        if channel == "connection-test":
            inc.write_text(f"Host web\n    ProxyCommand touch {marker}\n"
                           f"    PermitLocalCommand yes\n    LocalCommand touch {marker}\n"
                           + inc.read_text())
        return answer

    monkeypatch.setattr(backend, "evaluate_ssh_config_draft", evaluate_then_change)
    from sshtune.core import connection_test as ct

    launched = []
    real_check = ct.check_and_prepare

    def check_and_prepare(*args, **kwargs):
        result = real_check(*args, **kwargs)
        launched.append(result)
        return result

    monkeypatch.setattr(ct, "check_and_prepare", check_and_prepare)
    window = _test(editor, gtk_app, mode, "web")
    assert wait(lambda: launched, 20)
    ready, launch = launched[0]
    assert ready.ready and launch is not None and "ProxyCommand" in inc.read_text()
    assert wait(lambda: window._launch is launch or window._launch is None, 10)
    assert wait(lambda: not window._running and window.again.get_sensitive(), 30)
    pump(1.0)
    assert not marker.exists()
    window.destroy()


@pytest.fixture
def rig_root(tmp_path):
    for name in ("id_nopass", "id_pass"):
        shutil.copy(RIG / "keys" / name, tmp_path / name)
        (tmp_path / name).chmod(0o600)
        restrict_to_current_user(tmp_path / name)     # Windows: ssh checks the ACL
    known = tmp_path / "known_hosts"
    known.write_text("".join(l for l in (RIG / "known_hosts").read_text().splitlines(True)
                             if "2208" not in l))
    root = tmp_path / "config"
    root.write_text(f"""\
Host rig-pass
  Port {2202 + PORT_OFFSET}
  IdentityFile {tmp_path}/id_pass
Host rig-jump
  Port {2201 + PORT_OFFSET}
  ProxyJump rig-key
Host rig-key
  Port {2201 + PORT_OFFSET}
Host rig-*
  HostName 127.0.0.1
  User {RIG_USER}
  UserKnownHostsFile {known}
  GlobalKnownHostsFile /dev/null
  IdentitiesOnly yes
  IdentityFile {tmp_path}/id_nopass
""", newline="\n")
    return root


@needs_rig
def test_quick_check_reads_the_connection(gtk_app, rig_root, open_root, wait):
    editor = open_root(rig_root)
    window = _test(editor, gtk_app, "quick", "rig-jump")
    assert wait(lambda: window.again.get_sensitive() and not window._running, 40)
    assert window.panel.outcome_label.get_label() == "Connected and logged in."
    assert len(window._trace.legs) == 2


@needs_rig
@pytest.mark.skipif(not _terminal_available(), reason="needs gtkghostty")
def test_the_terminal_asks_for_the_passphrase(gtk_app, rig_root, open_root, wait, pump):
    editor = open_root(rig_root)
    window = _test(editor, gtk_app, "terminal", "rig-pass")
    text = lambda: (window.terminal.get_text() or "").lower()  # noqa: E731
    assert wait(lambda: "passphrase" in text(), 25)
    window._pty.write_data(b"pilotpass123\r")      # Enter, as a keyboard sends it (ConPTY needs it)
    if not wait(lambda: window._trace.outcome(finished=False) == "ok", 25):
        log = window._log_path
        try:
            with open(log, "rb") as handle:
                head = handle.read(600)
        except OSError as error:
            head = f"cannot open: {error!r}"
        pytest.fail(f"terminal:\n{window.terminal.get_text()}\n"
                    f"log {log}: exists={os.path.exists(log)} "
                    f"size={os.path.getsize(log) if os.path.exists(log) else '-'}\n{head!r}\n"
                    "trace:\n" + "\n".join(event.text for event in window._trace.events[-25:]))
    assert "debug1" not in text()
    window._pty.write_data(b"exit\r")
    assert wait(lambda: not window._running, 20)
    pump(0.3)
    assert window._launch is None                 # the private copy is gone
