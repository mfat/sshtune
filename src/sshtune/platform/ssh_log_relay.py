"""Run ssh with its diagnostics in a log the app can read while it runs.

The Test Terminal on Windows: Win32-OpenSSH opens an ``-E`` log for writing
with no read sharing, so nothing can follow it until ssh exits (seen on the
windows-2025 runner: "Permission denied" for the whole session). This relay
runs in the terminal instead of ssh: ssh keeps the console for input and
output, and its prompts, which Win32-OpenSSH writes to and reads from the
console itself (``_cputws`` / ``_getwch``); its stderr, with every jump host's
diagnostics, comes through a pipe and is appended to the log, as the ``sh``
wrapper does on POSIX.

    sshtune _ssh-log LOG -- ssh -F CONFIG -v HOST
"""
from __future__ import annotations

import os
import signal
import subprocess
import sys
from typing import List, Sequence

#: The argument that selects the relay (see ``sshtune.__main__``).
COMMAND = "_ssh-log"


def relay_prefix() -> List[str]:
    """How to start the relay: the console executable of a frozen Windows
    app (the windowed one has no console to give ssh), else this Python."""
    if getattr(sys, "frozen", False):
        folder = os.path.dirname(sys.executable)
        cli = os.path.join(folder, "sshtune-cli.exe")
        return [cli if os.path.exists(cli) else sys.executable, COMMAND]
    # From a checkout too, where sshtune is not installed: name its folder.
    source = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    bootstrap = ("import runpy, sys; sys.path.insert(0, sys.argv.pop(1)); "
                 "runpy.run_module('sshtune', run_name='__main__')")
    return [sys.executable, "-c", bootstrap, source, COMMAND]


def relay_argv(log: str, ssh_argv: Sequence[str]) -> List[str]:
    return [*relay_prefix(), log, "--", *ssh_argv]


def main(argv: Sequence[str]) -> int:
    if len(argv) < 3 or argv[1] != "--":
        print("usage: sshtune _ssh-log LOG -- ssh ARGS...", file=sys.stderr)
        return 2
    log, command = argv[0], list(argv[2:])
    # Ctrl+C reaches every process on the console: ssh decides what it
    # means (it passes it to the remote side); the relay waits for ssh.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    with open(log, "ab", buffering=0) as out:
        try:
            child = subprocess.Popen(command, stderr=subprocess.PIPE)
        except OSError as error:
            out.write(f"sshtune: could not start {command[0]}: {error}\n".encode())
            return 255
        assert child.stderr is not None
        for chunk in iter(lambda: child.stderr.read1(4096), b""):
            out.write(chunk)
        return child.wait()
