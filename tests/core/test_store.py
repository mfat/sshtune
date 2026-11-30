"""The store reads and writes files exactly as stored."""
from __future__ import annotations

import os
import stat

import pytest

from sshtune.core.store import ConfigStore
from sshtune.errors import ErrorCode, SshtuneError


@pytest.mark.parametrize("raw", [
    b"Host a\r\n  Port 2\r\n",              # CRLF
    b"Host a\n  Port 2",                     # no final newline
    b"\xef\xbb\xbfHost a\n",                 # BOM
    b"Host a\r\n  Port 2\n# mixed\r\n",      # mixed endings
])
def test_round_trip_keeps_bytes(tmp_path, raw):
    root = tmp_path / "config"
    root.write_bytes(raw)
    store = ConfigStore(root)
    text = store.get_text()
    store.replace_text(text.text, text.revision)
    assert root.read_bytes() == raw


def test_included_files_are_listed_and_named(tmp_path):
    (tmp_path / "config").write_text("Include more\nHost a\n")
    (tmp_path / "more").write_text("Host b\n")
    store = ConfigStore(tmp_path / "config")
    files = store.get_text().files
    assert [f.file for f in files] == ["", str(tmp_path / "more")]
    assert store.get_text(files[1].file).text == "Host b\n"
    with pytest.raises(SshtuneError) as caught:
        store.get_text(str(tmp_path / "elsewhere"))
    assert caught.value.code is ErrorCode.VALIDATION_FAILED


def test_stale_save_is_refused(tmp_path):
    root = tmp_path / "config"
    root.write_text("Host a\n")
    store = ConfigStore(root)
    loaded = store.get_text()
    root.write_text("Host changed\n")
    with pytest.raises(SshtuneError) as caught:
        store.replace_text("Host mine\n", loaded.revision)
    assert caught.value.code is ErrorCode.STALE_EDITOR
    assert root.read_text() == "Host changed\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_mode_is_kept(tmp_path):
    root = tmp_path / "config"
    root.write_text("Host a\n")
    os.chmod(root, 0o600)
    store = ConfigStore(root)
    loaded = store.get_text()
    store.replace_text("Host b\n", loaded.revision)
    assert stat.S_IMODE(os.stat(root).st_mode) == 0o600


def test_edit_through_a_link_edits_the_target(tmp_path):
    real = tmp_path / "dotfiles" / "ssh_config"
    real.parent.mkdir()
    real.write_text("Host a\n")
    link = tmp_path / "config"
    link.symlink_to(real)
    store = ConfigStore(link)
    loaded = store.get_text()
    store.replace_text("Host b\n", loaded.revision)
    assert link.is_symlink()
    assert real.read_text() == "Host b\n"
