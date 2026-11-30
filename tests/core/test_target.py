import pytest

from sshtune.core.target import Target, parse_target


@pytest.mark.parametrize("text, expected", [
    ("web", Target("web")),
    ("alice@web", Target("web", "alice")),
    ("web:2200", Target("web", None, 2200)),
    ("alice@web:2200", Target("web", "alice", 2200)),
    ("a@b@web", Target("web", "a@b")),
    ("[2001:db8::1]:2200", Target("2001:db8::1", None, 2200)),
    ("[2001:db8::1]", Target("2001:db8::1")),
    ("2001:db8::1", Target("2001:db8::1")),
    ("web:99999", Target("web:99999")),          # not a port: OpenSSH judges
    ("web:ssh", Target("web:ssh")),
    ("  web  ", Target("web")),
])
def test_parse_target(text, expected):
    assert parse_target(text) == expected


def test_ssh_args():
    assert parse_target("alice@web:2200").ssh_args() == ["-l", "alice", "-p", "2200", "web"]
