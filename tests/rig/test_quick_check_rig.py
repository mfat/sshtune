"""Quick Check against the SSH Pilot auth rig (~/sshpilot-authrig, ports
2201-2208 on 127.0.0.1). Opt in: SSHTUNE_RIG=1, rig up."""
from __future__ import annotations

import os
import shutil
from pathlib import Path

import pytest

from sshtune.platform.windows.acl import restrict_to_current_user

from sshtune.backend import LocalBackend
from sshtune.core import connection_test as ct
from sshtune.core import trace as t
from sshtune.core.target import parse_target
from sshtune.core.trust import TrustStore

RIG = Path(os.environ.get("SSHTUNE_RIG_DIR", Path.home() / "sshpilot-authrig"))
#: scripts/local-sshd-rig.py logs in as the user running it.
RIG_USER = os.environ.get("SSHTUNE_RIG_USER", "pilot")
#: ... and may sit on other ports (--port-offset) beside the real rig.
PORT_OFFSET = int(os.environ.get("SSHTUNE_RIG_PORT_OFFSET", "0"))
pytestmark = pytest.mark.skipif(
    os.environ.get("SSHTUNE_RIG") != "1" or not (RIG / "keys").is_dir(),
    reason="needs the auth rig: SSHTUNE_RIG=1",
)


@pytest.fixture
def rig(tmp_path):
    for name in ("id_nopass", "id_pass"):
        shutil.copy(RIG / "keys" / name, tmp_path / name)
        (tmp_path / name).chmod(0o600)
        restrict_to_current_user(tmp_path / name)     # Windows: ssh checks the ACL
    known = tmp_path / "known_hosts"
    known.write_text("".join(
        line for line in (RIG / "known_hosts").read_text().splitlines(True)
        if "2208" not in line
    ))
    config = tmp_path / "config"
    config.write_text(f"""\
Host rig-key
  Port {2201 + PORT_OFFSET}
Host rig-pass
  Port {2202 + PORT_OFFSET}
  IdentityFile {tmp_path}/id_pass
Host rig-pw
  Port {2203 + PORT_OFFSET}
Host rig-jump
  Port {2201 + PORT_OFFSET}
  ProxyJump rig-key
Host rig-refused
  Port {2299 + PORT_OFFSET}
Host rig-*
  HostName 127.0.0.1
  User {RIG_USER}
  UserKnownHostsFile {known}
  GlobalKnownHostsFile /dev/null
  IdentitiesOnly yes
  IdentityFile {tmp_path}/id_nopass
""", newline="\n")
    return LocalBackend(config, TrustStore(tmp_path / "trust.json"))


@pytest.mark.parametrize("host, outcome, legs", [
    ("rig-key", t.OUTCOME_OK, 1),
    ("rig-pass", t.OUTCOME_NEEDS_PASSPHRASE, 1),
    ("rig-pw", t.OUTCOME_NEEDS_PASSWORD, 1),
    ("rig-jump", t.OUTCOME_OK, 2),
    ("rig-refused", t.OUTCOME_CONNECT_REFUSED, 0),
])
def test_quick_check(rig, host, outcome, legs):
    text = rig.get_ssh_config_text().text
    target = parse_target(host)
    assert ct.readiness(rig, text, "", target, local=False).ready
    launch = ct.prepare(rig, text, "")
    try:
        result = ct.run_quick_check(launch, target)
    finally:
        launch.cleanup()
    assert result.outcome == outcome
    assert len(result.trace.legs) == legs
    # Trace lines name the user's file, not the private copy.
    assert all(f == str(rig.store.root_path) for f, _l, _p in result.trace.config_applied[:1])


def test_an_unsaved_draft_is_what_is_tested(rig):
    text = rig.get_ssh_config_text().text.replace(
        f"Port {2201 + PORT_OFFSET}\nHost rig-pass", f"Port {2299 + PORT_OFFSET}\nHost rig-pass")
    launch = ct.prepare(rig, text, "")
    try:
        result = ct.run_quick_check(launch, parse_target("rig-key"))
    finally:
        launch.cleanup()
    assert result.outcome == t.OUTCOME_CONNECT_REFUSED
