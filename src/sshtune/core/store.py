"""Reading and safely writing the files of one SSH configuration.

The functions below are copied from SSH Pilot (core/connections/
ssh_config_loader.py and ssh_config_store.py); see NOTICE. The store class
is sshtune's own: it reads text exactly as stored (no newline translation)
and writes through the hardened writer with a revision check.
"""
from __future__ import annotations

import errno
import getpass
import glob
import hashlib
import logging
import os
import re
import stat
import tempfile
from pathlib import Path
from typing import List, Mapping, Optional

from ..errors import ErrorCode, SshtuneError
from ..models import SshConfigFileRef, SshConfigText
from ..platform.fs import fsync_directory, makedirs_private
from ..platform import flatpak
from ..platform.paths import include_base_dir
from .backups import Backup, BackupError, BackupStore
from .ssh_config_document import include_patterns, split_config_lines

logger = logging.getLogger(__name__)


def _config_error(message: str) -> SshtuneError:
    return SshtuneError(ErrorCode.CONFIG_READ_FAILED, message)


def _store_error(message: str) -> SshtuneError:
    return SshtuneError(ErrorCode.PERSISTENCE_FAILED, message)


def _read_only_error() -> SshtuneError:
    return SshtuneError(ErrorCode.SSH_CONFIG_READ_ONLY, "The SSH configuration is read-only")


def _stale_error() -> SshtuneError:
    return SshtuneError(
        ErrorCode.STALE_EDITOR, "The SSH configuration changed since it was loaded"
    )


# CoreError in SSH Pilot; the copied functions catch it by that name.
CoreError = SshtuneError


_MAX_INCLUDE_DEPTH = 32


_TOKEN_RE = re.compile(r"%([%duilL])")


def _expand_ssh_tokens(value: str) -> str:
    """Expand host-independent ssh_config(5) percent tokens (%% %d %u %i %l %L)."""
    if not value or "%" not in value:
        return value
    home = os.path.expanduser("~")
    try:
        user = getpass.getuser()
    except Exception:
        user = ""
    try:
        import socket

        hostname = socket.gethostname()
    except Exception:
        hostname = ""
    mapping = {
        "%": "%",
        "d": home,
        "u": user,
        "i": str(os.getuid()) if hasattr(os, "getuid") else "",
        "l": hostname,
        "L": hostname.split(".")[0],
    }

    def _repl(match: "re.Match") -> str:
        token = match.group(1)
        return mapping.get(token, match.group(0))

    return _TOKEN_RE.sub(_repl, value)


def _resolve_config_files(
    root_path: Path,
    *,
    max_depth: int = _MAX_INCLUDE_DEPTH,
    content_overrides: Optional[Mapping[Path, bytes]] = None,
    watch_paths: Optional[set[Path]] = None,
) -> List[Path]:
    """Resolve *root_path* and its recursive Includes into ordered files.

    Missing exact includes are tolerated (ssh treats them as empty). Any file
    that exists but cannot be read raises a generic ``CoreError`` — the load
    is strict and returns no partial state. Include cycles and depth overflow
    stop recursion for that branch.
    """
    resolved: List[Path] = []
    visited = set()
    unreadable = []

    _MISSING = object()
    overrides = {
        Path(path).resolve(): bytes(content)
        for path, content in (content_overrides or {}).items()
    }

    def _read_lines(path: Path):
        override = overrides.get(path.resolve())
        if override is not None:
            try:
                return split_config_lines(override.decode("utf-8"))
            except UnicodeDecodeError:
                unreadable.append((path, "it is not valid UTF-8 text"))
                return None
        try:
            return split_config_lines(Path(flatpak.readable(str(path))).read_bytes().decode("utf-8"))
        except FileNotFoundError:
            return _MISSING  # missing include -> tolerated, treated as empty
        except UnicodeError:
            unreadable.append((path, "it is not valid UTF-8 text"))
            return None
        except OSError as exc:
            unreadable.append((path, exc.strerror or type(exc).__name__))
            return None

    def _resolve(path: Path, depth: int, stack: List[Path]) -> None:
        abs_path = path.resolve()
        if watch_paths is not None:
            watch_paths.add(abs_path)
        if abs_path in stack:
            return  # include cycle
        if depth > max_depth:
            return
        if abs_path in visited:
            return
        lines = _read_lines(abs_path)
        if lines is None:
            return
        if lines is _MISSING:
            return
        visited.add(abs_path)
        resolved.append(abs_path)
        stack.append(abs_path)
        base_dir = include_base_dir(root_path, abs_path)
        for raw_line in lines:
            try:
                patterns = include_patterns(raw_line)
            except ValueError:
                raise _config_error(
                    "SSH configuration contains an invalid Include header"
                ) from None
            if patterns is None:
                continue
            for pattern in patterns:
                expanded = os.path.expanduser(os.path.expandvars(
                    _expand_ssh_tokens(pattern)
                ))
                if not os.path.isabs(expanded):
                    expanded = os.path.join(base_dir, expanded)
                expanded = os.path.abspath(expanded)
                if watch_paths is not None:
                    if glob.has_magic(expanded):
                        candidate = expanded
                        while glob.has_magic(candidate):
                            parent = os.path.dirname(candidate)
                            if parent == candidate:
                                break
                            candidate = parent
                        watch_paths.add(Path(candidate))
                    else:
                        watch_paths.add(Path(expanded))
                        watch_paths.add(Path(expanded).parent)
                for matched in sorted(flatpak.glob(expanded)):
                    matched_path = Path(matched)
                    if flatpak.isdir(str(matched_path)):
                        if watch_paths is not None:
                            watch_paths.add(matched_path.resolve())
                        for fname in sorted(flatpak.glob(os.path.join(matched, "*"))):
                            _resolve(Path(fname), depth + 1, stack)
                    else:
                        _resolve(matched_path, depth + 1, stack)
        stack.pop()

    _resolve(root_path, 1, [])
    if unreadable:
        # The public error never names a path; the log must, or
        # "could not be read completely" is undiagnosable.
        for path, reason in unreadable:
            logger.warning(
                "SSH config file %s could not be read (%s); no connections "
                "are loaded until it can be",
                path,
                reason,
            )
        # ``details`` stays in the core (the views do not show it): it
        # lets a startup that cannot read the config name the file instead
        # of failing to start.
        raise CoreError(
            ErrorCode.CONFIG_PARSE_ERROR,
            "SSH configuration could not be read completely",
            details={"unreadable_path": str(unreadable[0][0])},
            diagnostic_category="unreadable",
        )
    return resolved


def _compute_revision(
    files: List[Path], content_overrides: Optional[Mapping[Path, bytes]] = None
) -> str:
    """Deterministic SHA-256 over each file's absolute identity + bytes.

    The per-file identity must depend only on the configuration document,
    never on the process that reads it.  Revisions are persisted (the
    sidecar's ``observed_ssh_revision``, a pending transaction's base/target
    revisions) and compared across restarts, so anything ambient in
    this hash makes an unchanged config look changed on the next launch.
    ``os.path.relpath`` resolved against the current working directory did
    exactly that: the same bytes hashed differently depending on where the
    process happened to be started from, which spuriously re-reconciled the
    sidecar on every launch and, with a pending intent on disk, turned a
    recoverable ABORT_BASE/FINALIZE_TARGET into an unrecoverable
    ``STALE_INTENT`` that permanently degrades identity state.
    """
    hasher = hashlib.sha256()
    overrides = {
        Path(key).resolve(): bytes(value)
        for key, value in (content_overrides or {}).items()
    }
    for path in files:
        resolved = path.resolve()
        try:
            data = overrides.get(resolved)
            if data is None:
                data = Path(flatpak.readable(str(path))).read_bytes()
        except OSError as exc:
            raise _config_error("SSH configuration could not be read completely") from exc
        hasher.update(resolved.as_posix().encode("utf-8"))
        hasher.update(b"\x00")
        hasher.update(data)
        hasher.update(b"\x00")
    return hasher.hexdigest()


def resolve_config_link(path: Path) -> Path:
    """Return the file an SSH config path names, following links like OpenSSH.

    OpenSSH reads ``~/.ssh/config`` through any symbolic link, so a config
    managed by Home Manager, GNU Stow or chezmoi is simply that file. The
    editor edits it in the same place. A dangling link resolves to its
    (missing) target, which then reads as empty and is never writable.
    """
    return Path(os.path.realpath(path))


def config_file_writable(path: Path) -> bool:
    """Whether the hardened writer can replace the SSH config file at *path*.

    The writer renames a same-directory temporary file over the file a link
    names, so that file's directory needs write+execute access and an
    existing file must itself be writable. A config that does not exist yet
    counts as writable when its own directory can still be created; a link
    whose target directory is missing (a sandbox hiding ``/nix/store``)
    does not. ``os.access`` also reports a read-only mount.
    """
    try:
        requested = Path(os.path.abspath(path))
        target = resolve_config_link(requested)
        directory = target.parent
        if not directory.exists():
            if target != requested:
                return False
            # The writer creates the config's own directory: look for the
            # nearest existing ancestor it would create it in.
            ancestor = directory
            while not ancestor.exists() and ancestor.parent != ancestor:
                ancestor = ancestor.parent
            return os.access(ancestor, os.W_OK | os.X_OK)
        if not os.access(directory, os.W_OK | os.X_OK):
            return False
        if target.exists():
            return os.access(target, os.W_OK)
        return True
    except OSError:
        return False


def _atomic_write_text(
    path: Path,
    text: str,
    *,
    expected_bytes: Optional[bytes] = None,
) -> None:
    """Atomically replace *path* with *text* using a same-directory temp file.

    - Rejects exact ``str`` input only.
    - Follows symbolic links the way OpenSSH reads them: a linked config
      (Home Manager, GNU Stow, chezmoi) is written in place at the file the
      link names, in that file's directory, so the link itself survives.
      The resolved file must not turn into a link before the replacement
      (a swap mid-write aborts).
    - Existing-file metadata failure is an error; mode 0600 is used only for
      genuinely new files; an existing safe mode is preserved.
    - Leaves no ``.bak`` copy beside the file, which would litter dotfiles
      repositories that a linked config lives in: :meth:`ConfigStore.replace_text`
      keeps the previous bytes in sshtune's own data folder first
      (:mod:`sshtune.core.backups`).
    - Flushes and ``fsync``s the temporary file, then the parent directory.
    - When *expected_bytes* is supplied, the target's current bytes must
      equal it immediately before replacement or a stale-state error is
      raised. This narrows and detects most read→write races; it cannot close
      the final interval before ``os.replace()`` without stronger locking or
      kernel primitives.
    - All public errors are generic (no paths, no OS text, no contents).
    """
    if type(text) is not str:
        raise TypeError("SSH configuration content must be exact text")

    requested = Path(path)
    try:
        target = resolve_config_link(requested)
    except OSError as exc:
        raise _store_error("The connection configuration could not be saved") from exc
    directory = target.parent

    # Existing-file metadata must be readable; a failure is an error.
    try:
        st = os.lstat(target)
    except FileNotFoundError:
        st = None
    except OSError as exc:
        raise _store_error("The connection configuration could not be saved") from exc
    if st is not None and stat.S_ISLNK(st.st_mode):
        raise _store_error("Refusing to write through a symbolic link")
    # A file sshtune cannot replace (a Home Manager link into the
    # read-only /nix/store, a read-only mount, plain permissions) gets its
    # own code so the frontend can say why instead of "could not be saved".
    if not config_file_writable(requested):
        logger.warning(
            "Not saving the SSH config: %s", "the file or its folder is not writable"
        )
        raise _read_only_error()

    try:
        # Only the config's own directory is ever created. A link whose
        # target directory is gone stays an error rather than conjuring
        # that directory into existence.
        if target == Path(os.path.abspath(requested)):
            makedirs_private(directory)
        elif not directory.is_dir():
            raise FileNotFoundError(str(directory))
    except OSError as exc:
        raise _store_error("The connection configuration could not be saved") from exc

    fd: Optional[int] = None
    tmp_name: Optional[str] = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            dir=str(directory), prefix=".sshtune-", suffix=".tmp"
        )
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as handle:
            fd = None  # os.fdopen took ownership
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())

        # Re-check the target immediately before replacement: it must still
        # be the same bytes we loaded (no concurrent writer) and must not
        # have become a symbolic link.
        try:
            st_now = os.lstat(target)
        except FileNotFoundError:
            st_now = None
        except OSError as exc:
            raise _store_error("The connection configuration could not be saved") from exc
        if st_now is not None and stat.S_ISLNK(st_now.st_mode):
            raise _store_error("Refusing to write through a symbolic link")
        # The link itself must still name the file we checked and read: a
        # link retargeted mid-write (even at a file with identical bytes,
        # which the content check below cannot tell apart) must not be
        # followed to a destination nobody validated.
        if resolve_config_link(requested) != target:
            logger.warning(
                "Not saving the SSH config: %s was retargeted during the save",
                requested,
            )
            raise _stale_error()
        if expected_bytes is not None:
            try:
                current = target.read_bytes() if st_now is not None else None
            except OSError as exc:
                raise _store_error(
                    "The connection configuration could not be saved"
                ) from exc
            if current != expected_bytes:
                raise _stale_error()

        os.replace(tmp_name, target)
        tmp_name = None

        if st is not None:
            os.chmod(target, stat.S_IMODE(st.st_mode))
        else:
            os.chmod(target, 0o600)

        # Parent-directory durability (the rename itself must be durable).
        try:
            fsync_directory(directory)
        except OSError as exc:
            # The replacement may already have succeeded; report generically.
            raise _store_error("The connection configuration could not be saved") from exc
    except CoreError:
        raise
    except OSError as exc:
        # The pre-check can race a chmod/remount, and access(2) can disagree
        # with the real call (ACLs, some FUSE mounts): report what happened.
        if exc.errno in (errno.EACCES, errno.EPERM, errno.EROFS):
            logger.warning(
                "Not saving the SSH config %s: %s", target, exc.strerror
            )
            raise _read_only_error() from exc
        raise _store_error("The connection configuration could not be saved") from exc
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        if tmp_name is not None:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass


def read_text_exact(path: Path) -> str:
    """The text of *path* as stored: UTF-8, newlines untouched (CRLF, a
    missing final newline and a BOM all survive a load and save)."""
    return Path(flatpak.readable(str(path))).read_bytes().decode("utf-8")


def display_name(path: Path) -> str:
    """*path* with the home folder shown as ``~``."""
    text = str(path)
    home = os.path.expanduser("~")
    if home and text.startswith(home + os.sep):
        return "~" + text[len(home):]
    return text


class ConfigStore:
    """One configuration: a root file and the files it reads through
    ``Include``. Files are named to the editor as the store lists them
    (empty for the root); any other name is refused."""

    def __init__(self, root_path: os.PathLike, backups: Optional[BackupStore] = None) -> None:
        self.root_path = Path(os.path.abspath(os.path.expanduser(str(root_path))))
        self.backups = backups if backups is not None else BackupStore()

    def config_files(self) -> List[Path]:
        files = [Path(item) for item in _resolve_config_files(self.root_path)]
        root = self.root_path
        return [root] + [item for item in files if item != root.resolve() and item != root]

    def config_file(self, name: str) -> Path:
        if not name:
            return self.root_path
        for item in self.config_files()[1:]:
            if str(item) == name:
                return item
        raise SshtuneError(
            ErrorCode.VALIDATION_FAILED, "The SSH configuration does not read this file"
        )

    def revision(self) -> str:
        return _compute_revision(_resolve_config_files(self.root_path))

    def watch_paths(self) -> List[Path]:
        """What to watch for the configuration to change: every file it
        reads (and the link that names it), and the folders an ``Include``
        looks in, so a new file matching a wildcard is noticed. A folder
        that does not exist yet is watched through the nearest one that
        does. Sorted, without repeats."""
        found = set()
        try:
            _resolve_config_files(self.root_path, watch_paths=found)
        except (CoreError, OSError):
            pass                    # unreadable now: the root at least
        found.add(self.root_path)
        found.add(self.root_path.parent)
        paths = set()
        for path in found:
            path = Path(path)
            while not path.exists() and path.parent != path:
                path = path.parent  # created later: seen from where it will be
            paths.add(path)
        return sorted(paths)

    def _file_refs(self):
        return tuple(
            SshConfigFileRef(
                file="" if index == 0 else str(item),
                display_name=display_name(item),
                writable=config_file_writable(item),
            )
            for index, item in enumerate(self.config_files())
        )

    def file_refs(self):
        """The configuration's files as the editor lists them, now."""
        return self._file_refs()

    def get_text(self, file: str = "") -> SshConfigText:
        target = self.config_file(file)
        try:
            text = read_text_exact(target)
        except FileNotFoundError:
            if target != self.root_path:
                raise _config_error("The SSH configuration could not be read") from None
            text = ""
        except (OSError, UnicodeError) as exc:
            raise _config_error("The SSH configuration could not be read") from exc
        return SshConfigText(
            text=text,
            revision=self.revision() or "empty",
            display_name=display_name(target),
            writable=config_file_writable(target),
            file="" if target == self.root_path else str(target),
            files=self._file_refs(),
        )

    def replace_text(self, text: str, expected_revision: str, file: str = "") -> SshConfigText:
        """Write *text* over *file*, if it is still at *expected_revision*.

        The file's bytes as they were are kept first (:meth:`backups`): a
        save that cannot keep them is not made (``BACKUP_FAILED``)."""
        target = self.config_file(file)
        if type(text) is not str:
            raise TypeError("SSH configuration content must be exact text")
        try:
            current = target.read_bytes() if target.exists() else None
            mode = stat.S_IMODE(os.stat(target).st_mode) if current is not None else 0
        except OSError as exc:
            raise _store_error("The connection configuration could not be saved") from exc
        if (self.revision() or "empty") != expected_revision:
            raise _stale_error()
        if current is not None and current != text.encode("utf-8"):
            try:
                self.backups.save(target, current, mode)
            except BackupError as exc:
                logger.warning("Not saving the SSH config: no backup could be made (%s)", exc)
                raise SshtuneError(
                    ErrorCode.BACKUP_FAILED,
                    "The previous version could not be kept, so nothing was saved",
                ) from exc
        _atomic_write_text(target, text, expected_bytes=current)
        return self.get_text(file)

    def list_backups(self, file: str = "") -> List[Backup]:
        """The kept earlier versions of *file*, newest first."""
        try:
            return self.backups.list(self.config_file(file))
        except BackupError as exc:
            raise _config_error("The earlier versions could not be read") from exc

    def backup_text(self, backup: Backup) -> str:
        """The text of an earlier version, to be restored as a draft."""
        try:
            return self.backups.read(backup).decode("utf-8")
        except (BackupError, UnicodeError) as exc:
            raise _config_error("The earlier version could not be read") from exc
