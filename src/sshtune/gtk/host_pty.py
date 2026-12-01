"""The Test Terminal's PTY in the Flatpak: made on the host, driven here.

A stand-in for GtkGhostty.Pty with what the Test Terminal uses (attach,
write_data, terminate, is_running, the "exited" callback). The PTY comes
from platform/host_pty_helper.py, run on the host with flatpak-spawn; this
side reads the master into the widget, writes the widget's input and
replies to it, and passes on size changes (gtkghostty adopts no foreign
PTY, so its I/O is driven from Python here).
"""
from __future__ import annotations

import array
import fcntl
import logging
import os
import signal
import socket
import struct
import subprocess
import termios
from pathlib import Path
from typing import Callable, List, Sequence

from gi.repository import GLib

logger = logging.getLogger(__name__)

_HELPER = Path(__file__).resolve().parents[1] / "platform" / "host_pty_helper.py"
_MARKER = b"SSHTUNE-PTY"


class HostPtyError(OSError):
    pass


class HostPty:
    def __init__(self, process: "subprocess.Popen", master: int) -> None:
        self._process = process
        self._master = master
        self._running = True
        self._exited: List[Callable] = []
        self._watch = GLib.io_add_watch(
            master, GLib.PRIORITY_DEFAULT, GLib.IO_IN | GLib.IO_HUP | GLib.IO_ERR, self._on_output)
        self._child = GLib.child_watch_add(GLib.PRIORITY_DEFAULT, process.pid, self._on_child)
        self._terminal = None

    @classmethod
    def spawn(cls, argv: Sequence[str], log: str, columns: int, rows: int,
              host_prefix: Sequence[str] = ()) -> "HostPty":
        """Run *argv* on the host on a host-made PTY; stderr to *log*.
        *host_prefix* replaces flatpak-spawn (tests run the helper here)."""
        ours, theirs = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        fd = theirs.fileno()
        prefix = list(host_prefix) or [
            "flatpak-spawn", "--host", "--watch-bus", f"--forward-fd={fd}", "python3"]
        command = [
            *prefix, "-c", _HELPER.read_text(encoding="utf-8"),
            str(fd), str(rows), str(columns), log, *argv,
        ]
        try:
            process = subprocess.Popen(command, pass_fds=(fd,), stdin=subprocess.DEVNULL)
        except OSError as error:
            ours.close()
            theirs.close()
            raise HostPtyError(f"flatpak-spawn failed: {error}") from error
        theirs.close()
        ours.settimeout(15)
        try:
            data, ancillary, _flags, _addr = ours.recvmsg(
                len(_MARKER), socket.CMSG_SPACE(array.array("i").itemsize))
        except OSError as error:
            process.kill()
            raise HostPtyError(f"no PTY from the host helper: {error}") from error
        finally:
            ours.close()
        fds = array.array("i")
        for level, kind, payload in ancillary:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                fds.frombytes(payload[: len(payload) - len(payload) % fds.itemsize])
        if data != _MARKER or not fds:
            process.kill()
            raise HostPtyError("the host helper sent no PTY (is python3 installed on the host?)")
        master = fds[0]
        os.set_blocking(master, False)
        return cls(process, master)

    # -- GtkGhostty.Pty's interface -------------------------------------------------

    def attach(self, terminal) -> None:
        self._terminal = terminal
        terminal.connect("input", lambda _t, data: self.write_data(data.get_data()))
        terminal.connect("reply", lambda _t, data: self.write_data(data.get_data()))
        terminal.connect("size-changed", lambda _t, columns, rows, _w, _h: self.resize(columns, rows))
        self.resize(terminal.get_columns(), terminal.get_rows())

    def connect(self, name: str, callback: Callable) -> None:
        if name != "exited":
            raise ValueError(name)
        self._exited.append(callback)

    def write_data(self, data: bytes) -> None:
        if self._master is None or not data:
            return
        view = memoryview(bytes(data))
        while view:
            try:
                written = os.write(self._master, view)
            except BlockingIOError:
                GLib.usleep(1000)
                continue
            except OSError:
                return
            view = view[written:]

    def resize(self, columns: int, rows: int) -> None:
        if self._master is not None and columns and rows:
            try:
                fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))
            except OSError:
                pass

    def terminate(self) -> None:
        """flatpak-spawn forwards SIGTERM to the helper; closing the master
        then hangs up the PTY, which ends ssh."""
        if self._process.poll() is None:
            self._process.send_signal(signal.SIGTERM)
        self._close_master()

    def is_running(self) -> bool:
        return self._running

    # -- internals -----------------------------------------------------------------

    def _on_output(self, fd, condition) -> bool:
        if condition & GLib.IO_IN:
            try:
                chunk = os.read(fd, 65536)
            except BlockingIOError:
                return True
            except OSError:
                chunk = b""
            if chunk:
                if self._terminal is not None:
                    self._terminal.feed_data(chunk)
                return True
        self._watch = 0
        return False

    def _close_master(self) -> None:
        if self._watch:
            GLib.source_remove(self._watch)
            self._watch = 0
        if self._master is not None:
            try:
                os.close(self._master)
            except OSError:
                pass
            self._master = None

    def _on_child(self, _pid, status) -> None:
        # Drain what ssh wrote last before saying it ended.
        while self._master is not None:
            try:
                chunk = os.read(self._master, 65536)
            except OSError:            # nothing more (EAGAIN), or hung up (EIO)
                break
            if not chunk:
                break
            if self._terminal is not None:
                self._terminal.feed_data(chunk)
        self._close_master()
        self._running = False
        try:
            code = os.waitstatus_to_exitcode(status)
        except ValueError:
            code = status
        for callback in self._exited:
            callback(self, code)
