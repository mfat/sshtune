"""Problems ssh would complain about, found by reading the files."""
from __future__ import annotations

import os

import pytest

from sshtune.core import diagnostics as d
from sshtune.platform import paths

posix_only = pytest.mark.skipif(os.name == "nt", reason="POSIX modes")


@pytest.fixture
def ssh_dir(tmp_path, monkeypatch):
    folder = tmp_path / "home" / ".ssh"
    folder.mkdir(parents=True)
    monkeypatch.setattr(paths, "openssh_user_dir", lambda: folder)
    monkeypatch.setattr(d, "openssh_user_dir", lambda: folder)
    return folder


def _codes(found):
    return [(f.code, f.line) for f in found]


def test_an_include_that_matches_nothing(ssh_dir, tmp_path):
    (ssh_dir / "conf.d").mkdir()
    (ssh_dir / "conf.d" / "a.conf").write_text("Host a\n")
    root = tmp_path / "config"
    root.write_text(
        "Include conf.d/*.conf\nInclude missing.conf\nInclude %h.conf\n"
        "Host x\n    Include ${SSHTUNE_UNSET_VAR}/y\n"
    )
    found = d.find_problems([root], root_checked=False)
    assert _codes(found) == [(d.INCLUDE_NO_MATCH, 2)]
    assert found[0].subject == "missing.conf" and found[0].severity == d.WARNING


@posix_only
def test_key_files(ssh_dir, tmp_path):
    good, open_key = ssh_dir / "id_good", ssh_dir / "id_open"
    good.write_text("k"); good.chmod(0o600)
    open_key.write_text("k"); open_key.chmod(0o644)
    root = tmp_path / "config"
    root.write_text(
        f"Host a\n    IdentityFile {good}\n    IdentityFile {open_key}\n"
        f"    IdentityFile {ssh_dir}/id_missing\n    IdentityFile none\n"
        f"    IdentityFile id_relative\n    IdentityFile ~/.ssh/%h\n"
        f"    CertificateFile {ssh_dir}/cert_missing.pub\n"
    )
    found = d.find_problems([root], root_checked=False)
    assert _codes(found) == [
        (d.KEY_FILE_OPEN, 3), (d.KEY_FILE_MISSING, 4), (d.KEY_FILE_MISSING, 8),
    ]


@posix_only
def test_permissions_follow_what_openssh_checks(ssh_dir, tmp_path):
    root, inc = tmp_path / "config", tmp_path / "inc.conf"
    root.write_text(f"Include {inc}\n")
    inc.write_text("Host a\n")
    root.chmod(0o666)
    inc.chmod(0o664)
    # A root given with -F is not checked; an included file always is.
    assert _codes(d.find_problems([root, inc], root_checked=False)) == [
        (d.CONFIG_GROUP_WRITABLE, 0),
    ]
    assert _codes(d.find_problems([root, inc], root_checked=True)) == [
        (d.CONFIG_WORLD_WRITABLE, 0), (d.CONFIG_GROUP_WRITABLE, 0),
    ]


def test_an_unsaved_draft_is_checked_instead_of_the_disk(ssh_dir, tmp_path):
    root = tmp_path / "config"
    root.write_text("Host a\n")
    found = d.find_problems([root], root_checked=False,
                            texts={str(root): "Include nothing-here\n"})
    assert _codes(found) == [(d.INCLUDE_NO_MATCH, 1)]
