"""Earlier versions kept before a save replaces a file (#14)."""
from __future__ import annotations

import os
import stat
import sys

import pytest

from sshtune.core import backups as b
from sshtune.core import store as store_module
from sshtune.core.backups import BackupStore
from sshtune.core.store import ConfigStore
from sshtune.errors import ErrorCode, SshtuneError


@pytest.fixture
def kept(tmp_path):
    return BackupStore(tmp_path / "kept")


def _store(path, kept):
    return ConfigStore(path, backups=kept)


def _save(store, text, file=""):
    return store.replace_text(text, store.revision() or "empty", file)


def test_the_exact_bytes_and_mode_are_kept(tmp_path, kept):
    root = tmp_path / "config"
    original = b"\xef\xbb\xbfHost a\r\n    User x"        # BOM, CRLF, no final newline
    root.write_bytes(original)
    root.chmod(0o640)
    store = _store(root, kept)
    _save(store, "Host a\n    User y\n")
    [backup] = store.list_backups()
    assert kept.read(backup) == original
    assert (backup.size, backup.path) == (len(original), str(root))
    if sys.platform != "win32":                   # no POSIX modes there
        assert backup.mode == 0o640
    if sys.platform != "win32":                   # no POSIX modes there
        assert stat.S_IMODE(os.stat(root).st_mode) == 0o640    # the saved file keeps its mode
    assert store.backup_text(backup) == original.decode("utf-8")
    # Private, and nowhere near the configuration.
    assert sorted(os.listdir(tmp_path)) == ["config", "kept"]
    if os.name != "nt":
        for folder, _dirs, files in os.walk(kept.directory):
            assert stat.S_IMODE(os.stat(folder).st_mode) == 0o700
            for name in files:
                assert stat.S_IMODE(os.stat(os.path.join(folder, name)).st_mode) == 0o600


def test_nothing_is_kept_for_a_new_file_or_an_unchanged_one(tmp_path, kept):
    root = tmp_path / "config"
    store = _store(root, kept)
    _save(store, "Host a\n")                 # new: nothing to keep
    _save(store, "Host a\n")                 # unchanged
    assert store.list_backups() == []


def test_each_save_keeps_the_version_before_it(tmp_path, kept):
    root = tmp_path / "config"
    root.write_text("one\n")
    store = _store(root, kept)
    for text in ("two\n", "three\n", "four\n"):
        _save(store, text)
    assert [store.backup_text(x) for x in store.list_backups()] == ["three\n", "two\n", "one\n"]


def test_the_newest_are_kept(tmp_path, kept, monkeypatch):
    monkeypatch.setattr(b, "KEEP", 3)
    root = tmp_path / "config"
    root.write_text("0\n")
    store = _store(root, kept)
    for n in range(1, 7):
        _save(store, f"{n}\n")
    assert [store.backup_text(x) for x in store.list_backups()] == ["5\n", "4\n", "3\n"]
    assert len(os.listdir(kept._folder(root))) == 6       # .bak and .json each


def test_an_included_file_is_kept_too(tmp_path, kept):
    inc = tmp_path / "inc.conf"
    inc.write_text("Host b\n")
    root = tmp_path / "config"
    root.write_text(f"Include {inc}\n")
    store = _store(root, kept)
    _save(store, "Host b\n    User z\n", str(inc))
    [backup] = store.list_backups(str(inc))
    assert store.backup_text(backup) == "Host b\n" and store.list_backups() == []


@pytest.mark.skipif(os.name == "nt", reason="symbolic links need privileges on Windows")
def test_a_linked_file_is_kept_as_the_file_it_names(tmp_path, kept):
    dotfiles = tmp_path / "dotfiles"
    dotfiles.mkdir()
    real = dotfiles / "ssh_config"
    real.write_text("Host a\n")
    link = tmp_path / "config"
    link.symlink_to(real)
    store = _store(link, kept)
    _save(store, "Host a\n    User y\n")
    assert link.is_symlink() and real.read_text() == "Host a\n    User y\n"
    [backup] = store.list_backups()
    assert backup.path == str(real) and kept.list(real) == [backup]
    assert sorted(os.listdir(dotfiles)) == ["ssh_config"]   # no litter in the repository


def test_a_stale_save_keeps_and_writes_nothing(tmp_path, kept):
    root = tmp_path / "config"
    root.write_text("one\n")
    store = _store(root, kept)
    revision = store.revision()
    root.write_text("changed elsewhere\n")
    with pytest.raises(SshtuneError) as raised:
        store.replace_text("mine\n", revision)
    assert raised.value.code is ErrorCode.STALE_EDITOR
    assert store.list_backups() == [] and root.read_text() == "changed elsewhere\n"


@pytest.mark.parametrize("how", ["a_file_in_the_way", "unwritable"])
def test_no_backup_no_save(tmp_path, how):
    if how == "unwritable" and (os.name == "nt" or os.geteuid() == 0):
        pytest.skip("POSIX modes, not root")
    where = tmp_path / "kept"
    if how == "a_file_in_the_way":
        where.write_text("not a folder")
    else:
        where.mkdir()
        where.chmod(0o500)
    root = tmp_path / "config"
    root.write_text("one\n")
    store = _store(root, BackupStore(where))
    try:
        with pytest.raises(SshtuneError) as raised:
            _save(store, "two\n")
        assert raised.value.code is ErrorCode.BACKUP_FAILED
        assert root.read_text() == "one\n"
    finally:
        if how == "unwritable":
            where.chmod(0o700)


def test_a_failed_write_leaves_the_file_and_its_backup(tmp_path, kept, monkeypatch):
    root = tmp_path / "config"
    root.write_text("one\n")
    store = _store(root, kept)

    def fail(*_args, **_kwargs):
        raise SshtuneError(ErrorCode.PERSISTENCE_FAILED, "disk full")

    monkeypatch.setattr(store_module, "_atomic_write_text", fail)
    with pytest.raises(SshtuneError):
        _save(store, "two\n")
    assert root.read_text() == "one\n"
    assert [store.backup_text(x) for x in store.list_backups()] == ["one\n"]


def test_backups_are_there_after_a_restart(tmp_path):
    root = tmp_path / "config"
    root.write_text("one\n")
    _save(_store(root, BackupStore(tmp_path / "kept")), "two\n")
    again = _store(root, BackupStore(tmp_path / "kept"))   # a new session
    [backup] = again.list_backups()
    assert again.backup_text(backup) == "one\n"


def test_the_default_place_is_sshtune_s_data_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "data"))
    root = tmp_path / "config"
    root.write_text("one\n")
    store = ConfigStore(root)
    _save(store, "two\n")
    assert store.backups.directory == tmp_path / "data" / "sshtune" / "backups"
    assert len(store.list_backups()) == 1


def test_a_damaged_backup_is_not_restored(tmp_path, kept):
    root = tmp_path / "config"
    root.write_text("one\n")
    store = _store(root, kept)
    _save(store, "two\n")
    [backup] = store.list_backups()
    (kept._folder(root) / f"{backup.id}.bak").write_text("tampered\n")
    with pytest.raises(SshtuneError):
        store.backup_text(backup)
