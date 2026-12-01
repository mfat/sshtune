"""The Flatpak's host PTY handoff, without a Flatpak: the helper runs here,
with the socket passed at the same descriptor number, as --forward-fd does."""
from __future__ import annotations

import sys

import pytest


@pytest.mark.skipif(sys.platform == "win32", reason="the Flatpak's helper: Linux only")
def test_handoff_prompt_log_and_status(tmp_path, pump, wait):
    from sshtune.gtk.host_pty import HostPty

    class FakeTerminal:
        def __init__(self):
            self.text = b""
            self.handlers = {}

        def feed_data(self, data):
            self.text += data

        def connect(self, name, callback):
            self.handlers[name] = callback

        def get_columns(self):
            return 100

        def get_rows(self):
            return 30

    log = tmp_path / "ssh.log"
    program = ["/bin/sh", "-c",
               'stty size; echo to-log >&2; printf "Password: " > /dev/tty; '
               'read answer; echo "got $answer"; exit 7']
    pty = HostPty.spawn(program, str(log), 100, 30, host_prefix=[sys.executable])
    terminal = FakeTerminal()
    pty.attach(terminal)
    exited = []
    pty.connect("exited", lambda _p, code: exited.append(code))
    assert wait(lambda: b"Password: " in terminal.text, 10)
    pty.write_data(b"secret\n")
    assert wait(lambda: exited, 10)
    pump(0.2)
    assert b"30 100" in terminal.text                 # the size it was given
    assert b"got secret" in terminal.text             # input reached the program
    assert b"to-log" not in terminal.text and log.read_text() == "to-log\n"
    assert exited == [7] and not pty.is_running()
