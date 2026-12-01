#!/usr/bin/env python3
"""A small stand-in for the SSH Pilot auth rig: the system's own sshd, run as
the current user on 127.0.0.1, so the rig tests (tests/rig, the rig cases in
tests/gui) run where podman does not, such as the macOS CI runner.

    scripts/local-sshd-rig.py up DIR [--port-offset N]   # prints the variables the tests read
    scripts/local-sshd-rig.py down DIR

--port-offset moves every port by N (for a machine where the real rig is
up). It covers the ports the tests use, with the auth rig's keys and passphrase:

    2201  key login (id_nopass); also the jump host (forwarding allowed)
    2202  key with a passphrase (id_pass, "pilotpass123")
    2203  password only (nobody can log in: the tests only need to be asked)

Nothing outside DIR is touched: host key, authorized keys, known_hosts and
the servers' logs and pid files all live there. On Windows each sshd runs
as SYSTEM through a scheduled task (only SYSTEM can log a user in), so
there it needs an administrator. A non-root sshd can only log
in its own user, which is why the tests take the user from SSHTUNE_RIG_USER.
"""
from __future__ import annotations

import getpass
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

PASSPHRASE = "pilotpass123"
PORTS = {
    2201: "AuthenticationMethods publickey\nPasswordAuthentication no\n",
    2202: "AuthenticationMethods publickey\nPasswordAuthentication no\n",
    2203: "AuthenticationMethods password\nPasswordAuthentication yes\n"
          "PubkeyAuthentication no\n",
}


def _sshd() -> str:
    system_root = os.environ.get("SystemRoot", r"C:\Windows")
    for path in ("/usr/sbin/sshd", "/usr/local/sbin/sshd",
                 os.path.join(system_root, "System32", "OpenSSH", "sshd.exe")):
        if os.access(path, os.X_OK):
            return path
    found = shutil.which("sshd")
    if not found:
        raise SystemExit("no sshd on this system")
    return found


def _keygen(path: Path, passphrase: str = "") -> None:
    if not path.exists():
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", passphrase,
                        "-C", "sshtune-rig", "-f", str(path)], check=True)


def private(path: Path) -> None:
    """Readable by this user only (and SYSTEM): ssh refuses a key others can
    read, on Windows by its ACL, which chmod does not change."""
    path.chmod(0o600)
    if sys.platform == "win32":
        subprocess.run(["icacls", str(path), "/inheritance:r", "/grant:r", f"{getpass.getuser()}:F",
                        "/grant:r", "*S-1-5-18:F"], check=True, capture_output=True)


def _cfg(path: Path) -> str:
    """A path as sshd_config takes it (forward slashes on Windows too)."""
    return path.as_posix()


def _port_open(port: int) -> bool:
    import socket

    with socket.socket() as sock:
        sock.settimeout(0.5)
        return sock.connect_ex(("127.0.0.1", port)) == 0


def up(root: Path, offset: int = 0) -> None:
    keys = root / "keys"
    keys.mkdir(parents=True, exist_ok=True)
    _keygen(keys / "id_nopass")
    _keygen(keys / "id_pass", PASSPHRASE)
    _keygen(root / "host_key")
    # Each port accepts only its own key, as on the auth rig: 2202 must not
    # let the passwordless key in, or "needs a passphrase" is never seen.
    for port, key in ((2201, "id_nopass"), (2202, "id_pass"), (2203, "id_nopass")):
        authorized = root / f"authorized_keys-{port}"
        authorized.write_text((keys / f"{key}.pub").read_text())
        private(authorized)
    for path in (keys / "id_nopass", keys / "id_pass", root / "host_key"):
        private(path)
    if sys.platform == "win32":
        # sshd running as SYSTEM wants its host key owned by and readable
        # only by SYSTEM and Administrators ("Bad permissions ... for user
        # <the user who made it>", seen on the windows-2025 runner).
        host_key = str(root / "host_key")
        for args in (["/setowner", "*S-1-5-32-544"],
                     ["/inheritance:r", "/grant:r", "*S-1-5-18:F", "/grant:r", "*S-1-5-32-544:F",
                      "/remove:g", getpass.getuser()]):
            subprocess.run(["icacls", host_key, *args], check=True, capture_output=True)
    host_pub = (root / "host_key.pub").read_text().split()
    (root / "known_hosts").write_text("".join(
        f"[127.0.0.1]:{port + offset} {host_pub[0]} {host_pub[1]}\n" for port in PORTS))
    (root / "offset").write_text(str(offset))

    sshd = _sshd()
    windows = sys.platform == "win32"
    for port, auth in PORTS.items():
        conf = root / f"sshd-{port}.conf"
        conf.write_text(
            f"Port {port + offset}\nListenAddress 127.0.0.1\n"
            f"HostKey {_cfg(root / 'host_key')}\n"
            + ("" if windows else f"PidFile {_cfg(root / f'sshd-{port}.pid')}\nUsePAM no\n")
            + f"AuthorizedKeysFile {_cfg(root / f'authorized_keys-{port}')}\n"
            # The rig folder is a scratch folder (often /tmp): its modes say
            # nothing about the user's home.
            "StrictModes no\nKbdInteractiveAuthentication no\n"
            "AllowTcpForwarding yes\nPermitTTY yes\nLogLevel VERBOSE\n" + auth)
        command = [sshd, "-f", str(conf), "-E", str(root / f"sshd-{port}.log")]
        if windows:
            # Windows' sshd logs a user in only when it runs as SYSTEM (it
            # needs to make the user's token): a one-off scheduled task,
            # which needs an administrator (as the CI runner's user is).
            task = f"sshtune-rig-{port + offset}"
            subprocess.run(["schtasks", "/Create", "/F", "/TN", task, "/RU", "SYSTEM",
                            "/SC", "ONCE", "/ST", "00:00",
                            "/TR", subprocess.list2cmdline(command)],
                           check=True, capture_output=True)
            subprocess.run(["schtasks", "/Run", "/TN", task], check=True, capture_output=True)
            (root / f"sshd-{port}.pid").write_text(task)
        else:
            subprocess.run(command, check=True)       # forks; writes its pid file
    for port in PORTS:
        for _ in range(100):
            if _port_open(port + offset):
                break
            time.sleep(0.1)
        else:
            log = root / f"sshd-{port}.log"
            print(log.read_text(errors="replace") if log.exists() else f"(no {log})")
            if windows:
                print(subprocess.run(["schtasks", "/Query", "/V", "/FO", "LIST",
                                      "/TN", f"sshtune-rig-{port + offset}"],
                                     capture_output=True, text=True).stdout)
            raise SystemExit(f"sshd on {port + offset} did not start")
    variables = {"SSHTUNE_RIG": "1", "SSHTUNE_RIG_DIR": str(root),
                 "SSHTUNE_RIG_USER": getpass.getuser(), "SSHTUNE_RIG_PORT_OFFSET": str(offset)}
    if os.environ.get("GITHUB_ENV"):           # for the CI job's later steps
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as env_file:
            env_file.writelines(f"{key}={value}\n" for key, value in variables.items())
    print("export " + " ".join(f"{key}={value}" for key, value in variables.items()))


def down(root: Path) -> None:
    for port in PORTS:
        pid = root / f"sshd-{port}.pid"
        try:
            if sys.platform == "win32":
                task = pid.read_text().strip()           # the scheduled task's name
                subprocess.run(["schtasks", "/End", "/TN", task], capture_output=True)
                subprocess.run(["schtasks", "/Delete", "/F", "/TN", task], capture_output=True)
            else:
                os.kill(int(pid.read_text().strip()), signal.SIGTERM)
        except (OSError, ValueError):
            pass
        pid.unlink(missing_ok=True)


def main(argv) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="sshd stand-in for the auth rig")
    parser.add_argument("action", choices=("up", "down"))
    parser.add_argument("dir", type=Path)
    parser.add_argument("--port-offset", type=int, default=0)
    args = parser.parse_args(argv)
    root = args.dir.resolve()
    if args.action == "up":
        up(root, args.port_offset)
    else:
        down(root)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
