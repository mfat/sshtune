"""Copies of a configuration file as it was before sshtune replaced it.

A save replaces the file atomically, but an unwanted save that succeeded
is just as final. So before a file is replaced, its bytes as they are are
copied here: in sshtune's own data folder (never beside the file, which
may live in a dotfiles repository), private to the user, one folder per
file, keyed by the file a link names (a linked config is the file it
names, as OpenSSH reads it).

Each copy is the exact bytes, with a note of where they came from, their
permissions, size, SHA-256 and when they were taken. A copy identical to
the newest one is not taken again; the newest :data:`KEEP` per file are
kept. A copy that cannot be taken stops the save (see
:class:`sshtune.core.store.ConfigStore`): nothing is overwritten without
one.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional

from ..platform.fs import makedirs_private
from ..platform.paths import get_data_dir

#: Copies kept per file, newest first.
KEEP = 20


class BackupError(OSError):
    """A copy could not be taken, listed or read back intact."""


@dataclass(frozen=True)
class Backup:
    """One copy: ``id`` names it within its file's folder."""

    id: str
    path: str               # the file the bytes were in
    saved: float            # when the copy was taken (seconds since the epoch)
    size: int
    mode: int               # the file's permission bits then
    sha256: str


def _write_private(path: Path, data: bytes) -> None:
    """Write *data* to *path* (0600) through a temporary file, durably."""
    temporary = path.with_name(path.name + ".tmp")
    descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    try:
        with os.fdopen(descriptor, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise


class BackupStore:
    """The copies of every file sshtune replaced, under *directory*
    (default: ``backups`` in sshtune's data folder)."""

    def __init__(self, directory: Optional[os.PathLike] = None) -> None:
        self.directory = Path(directory) if directory is not None else get_data_dir() / "backups"

    def _folder(self, path: os.PathLike) -> Path:
        real = os.path.realpath(os.fspath(path))
        return self.directory / hashlib.sha256(real.encode("utf-8", "surrogatepass")).hexdigest()[:24]

    def save(self, path: os.PathLike, data: bytes, mode: int) -> Backup:
        """Keep *data*, the bytes of *path* with permission bits *mode*.
        Raises :class:`BackupError` when the copy cannot be taken."""
        real = os.path.realpath(os.fspath(path))
        digest = hashlib.sha256(data).hexdigest()
        try:
            newest = self.list(real)
            if newest and newest[0].sha256 == digest:
                return newest[0]            # the same bytes are kept already
            folder = self._folder(real)
            # Each level its own: makedirs gives only the last one the mode.
            makedirs_private(self.directory)
            makedirs_private(folder)
            stamp = time.time()
            backup_id = time.strftime("%Y%m%d-%H%M%S", time.gmtime(stamp)) + (
                f"-{time.time_ns() % 1_000_000_000:09d}"
            )
            backup = Backup(backup_id, real, stamp, len(data), mode & 0o7777, digest)
            _write_private(folder / f"{backup_id}.bak", data)
            _write_private(folder / f"{backup_id}.json", json.dumps({
                "path": real, "saved": stamp, "size": len(data),
                "mode": backup.mode, "sha256": digest,
            }).encode("utf-8"))
        except OSError as error:
            raise BackupError(str(error)) from error
        self._prune(real)
        return backup

    def list(self, path: os.PathLike) -> List[Backup]:
        """The copies of *path*, newest first. A copy whose note is missing
        or unreadable is left out."""
        folder = self._folder(path)
        found: List[Backup] = []
        try:
            names = os.listdir(folder)
        except FileNotFoundError:
            return []
        except OSError as error:
            raise BackupError(str(error)) from error
        for name in names:
            if not name.endswith(".json"):
                continue
            backup_id = name[:-len(".json")]
            try:
                note = json.loads((folder / name).read_text(encoding="utf-8"))
                if not (folder / f"{backup_id}.bak").is_file():
                    continue
                found.append(Backup(
                    backup_id, str(note["path"]), float(note["saved"]), int(note["size"]),
                    int(note["mode"]), str(note["sha256"]),
                ))
            except (OSError, ValueError, KeyError, TypeError):
                continue
        found.sort(key=lambda b: (b.saved, b.id), reverse=True)
        return found

    def read(self, backup: Backup) -> bytes:
        """The bytes of *backup*, checked against its SHA-256."""
        try:
            data = (self._folder(backup.path) / f"{backup.id}.bak").read_bytes()
        except OSError as error:
            raise BackupError(str(error)) from error
        if hashlib.sha256(data).hexdigest() != backup.sha256:
            raise BackupError("the copy is damaged")
        return data

    def _prune(self, path: str) -> None:
        folder = self._folder(path)
        for old in self.list(path)[KEEP:]:
            for suffix in (".bak", ".json"):
                try:
                    os.unlink(folder / f"{old.id}{suffix}")
                except OSError:
                    pass
