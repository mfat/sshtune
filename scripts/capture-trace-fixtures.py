#!/usr/bin/env python3
"""Capture ``ssh -v`` logs for the trace parser's fixtures
(tests/fixtures/trace/<name>/) from this machine's ssh, against the rig
that scripts/local-sshd-rig.py started (it reads the variables that script
prints).

    eval "$(scripts/local-sshd-rig.py up /tmp/rig)"
    scripts/capture-trace-fixtures.py OUTDIR

Paths and the user name are made neutral (/home/user/.ssh, pilot), as in
the fixtures already there. One log per case, named as tests/core/test_trace.py
expects them.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

CASES = ("ok", "passphrase", "password", "jump", "refused", "dns",
         "unknown_hostkey", "changed_hostkey")


def main(argv) -> int:
    if len(argv) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    out = Path(argv[0]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    rig = Path(os.environ["SSHTUNE_RIG_DIR"])
    user = os.environ["SSHTUNE_RIG_USER"]
    offset = int(os.environ.get("SSHTUNE_RIG_PORT_OFFSET", "0"))
    home = rig / "capture-home"
    ssh_dir = home / ".ssh"
    shutil.rmtree(home, ignore_errors=True)
    ssh_dir.mkdir(parents=True)
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    private = __import__("local-sshd-rig").private
    for name in ("id_nopass", "id_pass"):
        shutil.copy(rig / "keys" / name, ssh_dir / name)
        private(ssh_dir / name)
    known = (rig / "known_hosts").read_text()
    (ssh_dir / "known_hosts").write_text(known)
    (ssh_dir / "known_hosts_empty").write_text("")
    # Another key in place of 2201's: the host key "changed".
    subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(ssh_dir / "other")],
                   check=True)
    other = (ssh_dir / "other.pub").read_text().split()
    (ssh_dir / "known_hosts_changed").write_text(
        f"[127.0.0.1]:{2201 + offset} {other[0]} {other[1]}\n")
    p = lambda port: port + offset  # noqa: E731
    config = ssh_dir / "config"
    config.write_text(f"""\
Host rig-key
  Port {p(2201)}
Host rig-pass
  Port {p(2202)}
  IdentityFile {ssh_dir}/id_pass
Host rig-pw
  Port {p(2203)}
Host rig-jump
  Port {p(2201)}
  ProxyJump rig-key
Host rig-refused
  Port {p(2299)}
Host rig-dns
  HostName nohost.invalid
Host rig-unknown
  Port {p(2201)}
  UserKnownHostsFile {ssh_dir}/known_hosts_empty
  StrictHostKeyChecking yes
Host rig-changed
  Port {p(2201)}
  UserKnownHostsFile {ssh_dir}/known_hosts_changed
Host rig-*
  HostName 127.0.0.1
  User {user}
  UserKnownHostsFile {ssh_dir}/known_hosts
  GlobalKnownHostsFile /dev/null
  IdentitiesOnly yes
  IdentityFile {ssh_dir}/id_nopass
""")
    private(config)
    hosts = {"ok": "rig-key", "passphrase": "rig-pass", "password": "rig-pw",
             "jump": "rig-jump", "refused": "rig-refused", "dns": "rig-dns",
             "unknown_hostkey": "rig-unknown", "changed_hostkey": "rig-changed"}
    for case in CASES:
        result = subprocess.run(
            ["ssh", "-v", "-F", str(config), "-o", "BatchMode=yes",
             "-o", "ConnectTimeout=10", hosts[case], "true"],
            stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        text = result.stderr
        # Win32-OpenSSH logs paths with doubled backslashes, some with "/".
        for real, neutral in ((ssh_dir, "/home/user/.ssh"), (rig, "/srv/rig")):
            for form in (str(real).replace("\\", "\\\\"), str(real), real.as_posix()):
                text = text.replace(form, neutral)
        text = text.replace(f"'{user}'", "'pilot'").replace(f"{user}@", "pilot@")
        if offset:
            for port in (2201, 2202, 2203, 2299):
                text = text.replace(str(port + offset), str(port))
        (out / f"{case}.log").write_text(text)
        print(f"{case}: ssh exit {result.returncode}, {len(text.splitlines())} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
