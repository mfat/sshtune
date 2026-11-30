"""Which ``Match exec`` commands the user allowed, per configuration.

A configuration sshtune opens may come from anywhere, so nothing it would
run is trusted until the user says so. Agreement is to one command, word
for word, for one root (by its real path): an edited command, or the same
command in another configuration, is asked about again.

Kept as JSON in sshtune's config folder; GTK-free, shared by the window and
the command line.
"""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Dict, Iterable, List, Optional, Tuple

from ..platform.fs import makedirs_private
from ..platform.paths import get_config_dir

logger = logging.getLogger(__name__)

_VERSION = 1


def root_key(root_path) -> str:
    """The identity a root is trusted under: its real, absolute path."""
    return os.path.normcase(os.path.realpath(os.path.expanduser(str(root_path))))


class TrustStore:
    def __init__(self, path=None) -> None:
        self._path = str(path or get_config_dir() / "trust.json")
        self._lock = threading.Lock()

    @property
    def path(self) -> str:
        return self._path

    def _read(self) -> Dict[str, List[str]]:
        try:
            with open(self._path, encoding="utf-8") as handle:
                data = json.load(handle)
        except FileNotFoundError:
            return {}
        except (OSError, ValueError):
            # Unreadable trust is no trust: everything is asked again.
            logger.warning("Trust file unreadable; nothing is trusted", exc_info=True)
            return {}
        roots = data.get("roots") if isinstance(data, dict) else None
        if not isinstance(roots, dict):
            return {}
        return {
            str(key): [c for c in value if isinstance(c, str) and c]
            for key, value in roots.items() if isinstance(value, list)
        }

    def _write(self, roots: Dict[str, List[str]]) -> None:
        folder = os.path.dirname(self._path)
        makedirs_private(folder)
        temporary = self._path + ".tmp"
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            json.dump({"version": _VERSION, "roots": roots}, handle, indent=2, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, self._path)

    def trusted(self, root_path) -> Tuple[str, ...]:
        with self._lock:
            return tuple(self._read().get(root_key(root_path), ()))

    def trust(self, root_path, commands: Iterable[str]) -> None:
        wanted = [c for c in commands if isinstance(c, str) and c]
        if not wanted:
            return
        with self._lock:
            roots = self._read()
            current = roots.setdefault(root_key(root_path), [])
            for command in wanted:
                if command not in current:
                    current.append(command)
            self._write(roots)

    def forget(self, root_path, commands: Optional[Iterable[str]] = None) -> None:
        """Withdraw trust: in *commands*, or every command of the root."""
        with self._lock:
            roots = self._read()
            key = root_key(root_path)
            if key not in roots:
                return
            if commands is None:
                del roots[key]
            else:
                drop = set(commands)
                roots[key] = [c for c in roots[key] if c not in drop]
                if not roots[key]:
                    del roots[key]
            self._write(roots)
