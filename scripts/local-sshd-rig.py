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
the servers' logs and pid files all live there. A non-root sshd can only log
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
    for path in ("/usr/sbin/sshd", "/usr/local/sbin/sshd"):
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
        authorized.chmod(0o600)
    for path in (keys / "id_nopass", keys / "id_pass", root / "host_key"):
        path.chmod(0o600)
    host_pub = (root / "host_key.pub").read_text().split()
    (root / "known_hosts").write_text("".join(
        f"[127.0.0.1]:{port + offset} {host_pub[0]} {host_pub[1]}\n" for port in PORTS))
    (root / "offset").write_text(str(offset))

    sshd = _sshd()
    for port, auth in PORTS.items():
        conf = root / f"sshd-{port}.conf"
        conf.write_text(
            f"Port {port + offset}\nListenAddress 127.0.0.1\n"
            f"HostKey {root / 'host_key'}\nPidFile {root / f'sshd-{port}.pid'}\n"
            f"AuthorizedKeysFile {root / f'authorized_keys-{port}'}\n"
            # The rig folder is a scratch folder (often /tmp): its modes say
            # nothing about the user's home.
            "StrictModes no\nUsePAM no\nKbdInteractiveAuthentication no\n"
            "AllowTcpForwarding yes\nPermitTTY yes\nLogLevel VERBOSE\n" + auth)
        subprocess.run([sshd, "-f", str(conf), "-E", str(root / f"sshd-{port}.log")], check=True)
    for port in PORTS:                      # sshd forks; wait for its pid file
        pid = root / f"sshd-{port}.pid"
        for _ in range(50):
            if pid.exists():
                break
            time.sleep(0.1)
        else:
            raise SystemExit(f"sshd on {port} did not start; see {root}/sshd-{port}.log")
    print(f"export SSHTUNE_RIG=1 SSHTUNE_RIG_DIR={root} SSHTUNE_RIG_USER={getpass.getuser()}"
          f" SSHTUNE_RIG_PORT_OFFSET={offset}")


def down(root: Path) -> None:
    for port in PORTS:
        pid = root / f"sshd-{port}.pid"
        try:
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
