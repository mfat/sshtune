"""The trace parser against real ssh -vv logs of OpenSSH 8.9-10.6
(tests/fixtures/trace, captured against the auth rig)."""
from __future__ import annotations

from pathlib import Path

import pytest

from sshtune.core import trace as t

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "trace"
VERSIONS = sorted(p.name for p in FIXTURES.iterdir())

EXPECTED = {
    "ok": t.OUTCOME_OK,
    "passphrase": t.OUTCOME_NEEDS_PASSPHRASE,
    "password": t.OUTCOME_NEEDS_PASSWORD,
    "kbdint": t.OUTCOME_NEEDS_PASSWORD,
    "jump": t.OUTCOME_OK,
    "refused": t.OUTCOME_CONNECT_REFUSED,
    "dns": t.OUTCOME_RESOLVE_FAILED,
    "unknown_hostkey": t.OUTCOME_HOSTKEY_UNKNOWN,
    "changed_hostkey": t.OUTCOME_HOSTKEY_CHANGED,
}


def _cases():
    for version in VERSIONS:
        for name, outcome in EXPECTED.items():
            path = FIXTURES / version / f"{name}.log"
            if path.exists():
                yield pytest.param(path, outcome, id=f"{version}-{name}")


def test_every_version_has_fixtures():
    assert VERSIONS == ["macos-9.9", "openssh-10.2", "openssh-10.6", "openssh-8.9", "openssh-9.2",
                        "windows-9.5"]


@pytest.mark.parametrize("path, outcome", list(_cases()))
def test_outcome(path, outcome):
    assert t.parse(path.read_text()).outcome() == outcome


@pytest.mark.parametrize("version", VERSIONS)
def test_a_good_connection(version):
    trace = t.parse((FIXTURES / version / "ok.log").read_text())
    (leg,) = trace.legs
    assert (leg.host, leg.port, leg.user) == ("127.0.0.1", "2201", "pilot")
    assert all(state == t.OK for state in leg.stages.values())
    assert leg.method_used == "publickey"
    assert leg.keys_accepted == ["/home/user/.ssh/id_nopass"]
    assert leg.known_in[0] == "/home/user/.ssh/known_hosts"
    # The server: the auth rig's (9.2), or the macOS or Windows runner's
    # own sshd (scripts/local-sshd-rig.py, scripts/capture-trace-fixtures.py).
    assert leg.software.startswith({"macos": "OpenSSH_9.9", "windows": "OpenSSH_for_Windows_9.5"}
                                   .get(version.split("-")[0], "OpenSSH_9.2"))
    assert [line for _f, line, _p in trace.config_applied][:1] == [1]


@pytest.mark.parametrize("version", VERSIONS)
def test_a_jump_host_is_its_own_leg(version):
    trace = t.parse((FIXTURES / version / "jump.log").read_text())
    hop, destination = trace.legs
    assert hop.method_used == destination.method_used == "publickey"
    assert not hop.via_proxy and destination.via_proxy
    assert hop.stages[t.CONNECT] == t.OK and destination.stages[t.AUTH] == t.OK
    assert trace.proxies


@pytest.mark.parametrize("version", VERSIONS)
def test_failures_say_where_they_stopped(version):
    refused = t.parse((FIXTURES / version / "refused.log").read_text())
    assert refused.destination.stages[t.CONNECT] == t.FAILED
    assert refused.destination.port == "2299" and not refused.legs
    dns = t.parse((FIXTURES / version / "dns.log").read_text())
    assert dns.destination.stages[t.RESOLVE] == t.FAILED
    assert dns.destination.host == "nohost.invalid"
    changed = t.parse((FIXTURES / version / "changed_hostkey.log").read_text())
    assert changed.destination.stages[t.HOSTKEY] == t.FAILED
    assert Path(changed.destination.offending[0]).name.startswith("known_hosts")
    passphrase = t.parse((FIXTURES / version / "passphrase.log").read_text())
    assert passphrase.destination.keys_accepted == ["/home/user/.ssh/id_pass"]


def test_a_live_log_is_running_until_it_ends():
    text = (FIXTURES / "openssh-10.2" / "ok.log").read_text().splitlines()
    trace = t.Trace()
    for line in text[:20]:
        trace.feed(line)
    assert trace.outcome(finished=False) == t.OUTCOME_RUNNING
    for line in text[20:]:
        trace.feed(line)
    assert trace.outcome(finished=False) == t.OUTCOME_OK


def test_unknown_lines_are_kept():
    trace = t.parse("debug1: something new\nA banner from the server\n")
    assert [e.kind for e in trace.events] == ["other", "message"]
    assert trace.messages == ["A banner from the server"]


@pytest.mark.parametrize("version", VERSIONS)
def test_a_jump_host_login_alone_is_not_the_connection(version):
    """Read live, a jump log must not say OK once the jump host logs in:
    the destination logs in after it."""
    lines = (FIXTURES / version / "jump.log").read_text().splitlines()
    trace = t.Trace()
    outcomes = []
    for line in lines:
        trace.feed(line)
        outcomes.append((trace.logins, trace.outcome(finished=False)))
    first_ok = next(index for index, (_l, outcome) in enumerate(outcomes) if outcome == t.OUTCOME_OK)
    assert outcomes[first_ok][0] == 2                     # both logins seen
    assert all(o != t.OUTCOME_OK for logins, o in outcomes if logins < 2)


@pytest.mark.parametrize("version", VERSIONS)
def test_the_version_line_is_no_message(version):
    trace = t.parse((FIXTURES / version / "ok.log").read_text())
    assert trace.processes == 1
    assert not any(m.startswith("OpenSSH_") for m in trace.messages)


# -- macOS (OpenSSH 9.9p2, LibreSSL) and Win32-OpenSSH 9.5p2 are the
# -- per-version sets macos-9.9 and windows-9.5 ----------------------------------

# -- Win32-OpenSSH (9.5p2, GitHub's windows-2025 runner) ---------------------

#: Logs outside the per-version set (tests/fixtures/trace-extra).
EXTRA = Path(__file__).resolve().parents[1] / "fixtures" / "trace-extra"
WINDOWS = EXTRA / "windows"


def test_windows_paths_come_back_as_written():
    """Win32-OpenSSH doubles every backslash in the paths it logs."""
    trace = t.parse((WINDOWS / "unprotected_key.log").read_text())
    assert trace.win32 and trace.processes == 1
    assert trace.config_applied[0][0] == r"C:\Users\user\.ssh\config"
    assert trace.destination.keys_accepted == [r"C:\Users\user\.ssh/id_nopass"]


def test_a_key_others_can_read_is_not_a_passphrase_question():
    """ssh refuses to load it ("bad permissions"): saying it needs its
    passphrase sent people to the Test Terminal for nothing."""
    trace = t.parse((WINDOWS / "unprotected_key.log").read_text())
    assert trace.outcome() == t.OUTCOME_KEY_PERMISSIONS
    assert trace.destination.keys_unprotected == [r"C:\Users\user\.ssh/id_nopass"]


def test_a_key_others_can_read_on_linux():
    """The same on Linux (OpenSSH 10.2): a mode 644 key."""
    trace = t.parse((EXTRA / "unprotected_key-openssh-10.2.log").read_text())
    assert trace.outcome() == t.OUTCOME_KEY_PERMISSIONS
    assert trace.destination.keys_unprotected == ["/home/user/.ssh/id_nopass"]


def test_windows_reports_a_refused_connection_after_the_banner():
    trace = t.parse((WINDOWS / "refused.log").read_text())
    assert trace.outcome() == t.OUTCOME_CONNECT_REFUSED
    assert (trace.destination.host, trace.destination.port) == ("127.0.0.1", "2299")
