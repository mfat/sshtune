"""Run on the HOST by the Flatpak's Test Terminal (python3 -c), never imported
by the app itself: standard library only, any Python 3.

    host_pty_helper SOCKET_FD ROWS COLS LOG ARGV...

The sandbox cannot make a PTY the host can use (its /dev/pts is a separate
devpts instance), so this makes the pair on the host, hands the master to
sshtune over SOCKET_FD (forwarded by flatpak-spawn --forward-fd), runs ARGV
(the user's ssh) on the slave as its controlling terminal with stderr in LOG
(ssh's diagnostics, its jump hosts' too; prompts still reach the terminal
through /dev/tty), and exits with ARGV's status. The same handoff as SSH
Pilot's local-shell agent.
"""
import array
import fcntl
import os
import pty
import socket
import struct
import sys
import termios

MARKER = b"SSHTUNE-PTY"


def main():
    sock_fd, rows, cols, log = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3]), sys.argv[4]
    argv = sys.argv[5:]
    master, slave = pty.openpty()
    # openpty() leaves 0x0; ssh reads the size before the terminal sets it.
    fcntl.ioctl(master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))
    sock = socket.socket(fileno=sock_fd, family=socket.AF_UNIX, type=socket.SOCK_STREAM)
    sock.sendmsg([MARKER], [(socket.SOL_SOCKET, socket.SCM_RIGHTS, array.array("i", [master]))])
    sock.close()
    pid = os.fork()
    if pid == 0:
        try:
            os.close(master)
            # setsid() makes this a session and process group leader; a
            # setpgid(0, 0) after it would fail with EPERM.
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
            os.dup2(slave, 0)
            os.dup2(slave, 1)
            os.dup2(os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), 2)
            if slave > 2:
                os.close(slave)
            for name in ("SSH_ASKPASS", "SSH_ASKPASS_REQUIRE"):
                os.environ.pop(name, None)
            os.environ["TERM"] = "xterm-256color"
            os.execvp(argv[0], argv)
        finally:
            os._exit(127)
    # The terminal owns the master now; a copy here would keep the PTY open
    # (and ssh unaware of a hangup) after the window closes.
    os.close(master)
    os.close(slave)
    _pid, status = os.waitpid(pid, 0)
    if os.WIFEXITED(status):
        sys.exit(os.WEXITSTATUS(status))
    sys.exit(128 + os.WTERMSIG(status))


if __name__ == "__main__":
    main()
