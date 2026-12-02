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


def test_included_files_are_listed_and_named(tmp_path, monkeypatch):
    """A relative Include resolves in ~/.ssh, as OpenSSH resolves it, even
    for a configuration opened from elsewhere; never next to the file."""
    from sshtune.platform import paths

    ssh_dir = tmp_path / "home" / ".ssh"
    ssh_dir.mkdir(parents=True)
    monkeypatch.setattr(paths, "openssh_user_dir", lambda: ssh_dir)
    elsewhere = tmp_path / "work"
    elsewhere.mkdir()
    (elsewhere / "config").write_text(f"Include more\nInclude {tmp_path}/abs.conf\nHost a\n", newline="\n")
    (elsewhere / "more").write_text("Host decoy\n", newline="\n")        # what OpenSSH does NOT read
    (ssh_dir / "more").write_text("Host b\n", newline="\n")
    (tmp_path / "abs.conf").write_text("Host c\n", newline="\n")
    store = ConfigStore(elsewhere / "config")
    files = store.get_text().files
    assert [f.file for f in files] == ["", str(ssh_dir / "more"), str(tmp_path / "abs.conf")]
    assert store.get_text(files[1].file).text == "Host b\n"
    with pytest.raises(SshtuneError) as caught:
        store.get_text(str(elsewhere / "more"))
    assert caught.value.code is ErrorCode.VALIDATION_FAILED


def test_stale_save_is_refused(tmp_path):
    root = tmp_path / "config"
    root.write_text("Host a\n", newline="\n")
    store = ConfigStore(root)
    loaded = store.get_text()
    root.write_text("Host changed\n", newline="\n")
    with pytest.raises(SshtuneError) as caught:
        store.replace_text("Host mine\n", loaded.revision)
    assert caught.value.code is ErrorCode.STALE_EDITOR
    assert root.read_text() == "Host changed\n"


@pytest.mark.skipif(os.name == "nt", reason="POSIX modes")
def test_mode_is_kept(tmp_path):
    root = tmp_path / "config"
    root.write_text("Host a\n", newline="\n")
    os.chmod(root, 0o600)
    store = ConfigStore(root)
    loaded = store.get_text()
    store.replace_text("Host b\n", loaded.revision)
    assert stat.S_IMODE(os.stat(root).st_mode) == 0o600


def test_edit_through_a_link_edits_the_target(tmp_path):
    real = tmp_path / "dotfiles" / "ssh_config"
    real.parent.mkdir()
    real.write_text("Host a\n", newline="\n")
    link = tmp_path / "config"
    link.symlink_to(real)
    store = ConfigStore(link)
    loaded = store.get_text()
    store.replace_text("Host b\n", loaded.revision)
    assert link.is_symlink()
    assert real.read_text() == "Host b\n"


def test_what_is_watched_covers_the_include_graph(tmp_path):
    """#17: the folders an Include looks in are watched (a new matching
    file), a folder not there yet through the nearest one that is, and
    every file read."""
    folder = tmp_path / "config.d"
    folder.mkdir()
    (folder / "a.conf").write_text("Host a\n")
    exact = tmp_path / "exact.conf"
    exact.write_text("Host e\n")
    root = tmp_path / "config"
    root.write_text(
        f"Include {folder}/*.conf\nInclude {tmp_path}/later.d/*.conf\nInclude {exact}\n"
    )
    paths = set(ConfigStore(root).watch_paths())
    assert {root, folder, folder / "a.conf", exact, tmp_path} <= paths
    assert not any("later.d" in str(p) for p in paths)      # watched through tmp_path


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need privileges on Windows")
def test_a_linked_root_is_watched_as_link_and_file(tmp_path):
    real = tmp_path / "dotfiles" / "ssh_config"
    real.parent.mkdir()
    real.write_text("Host a\n")
    link = tmp_path / "config"
    link.symlink_to(real)
    paths = set(ConfigStore(link).watch_paths())
    assert {link, real} <= paths


def test_a_concurrent_write_is_never_overwritten(tmp_path):
    """Another program writes the file after the save checked its revision
    and kept its backup, right before the replacement: the save stops, and
    the other program's text stays."""
    from sshtune.core.backups import BackupStore

    root = tmp_path / "config"
    root.write_text("Host a\n")

    class WritesMeanwhile(BackupStore):
        def save(self, path, data, mode):
            kept = super().save(path, data, mode)
            root.write_text("Host theirs\n")
            return kept

    store = ConfigStore(root, backups=WritesMeanwhile(tmp_path / "kept"))
    text = store.get_text()
    with pytest.raises(SshtuneError) as raised:
        store.replace_text("Host mine\n", text.revision)
    assert raised.value.code is ErrorCode.STALE_EDITOR
    assert root.read_text() == "Host theirs\n"


@pytest.mark.parametrize("raw", [
    "Host\n",                                   # no pattern
    'Host "unterminated\n    User x\n',         # an unclosed quote
    "    \tUser x\n=Port\nNotAKeyword yes\n",   # odd spacing, no keyword, unknown keyword
    "Match\nInclude\n",                         # arguments missing
])
def test_malformed_input_is_still_read_and_kept(tmp_path, raw):
    root = tmp_path / "config"
    root.write_text(raw)
    store = ConfigStore(root)
    text = store.get_text()
    assert text.text == raw
    store.replace_text(text.text, text.revision)
    assert root.read_text() == raw
