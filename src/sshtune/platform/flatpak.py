"""Running inside the Flatpak: the host's ssh, the host's /etc/ssh.

sshtune's purpose is to show what the user's own ssh does, so in the
Flatpak every ssh runs on the host (``flatpak-spawn --host``; the manifest
grants org.freedesktop.Flatpak for it) and reads files where the host has
them. The sandbox sees the user's ~/.ssh at its real path (--filesystem),
but the host's /etc only under /run/host/etc (--filesystem=host-etc:ro):
paths stay host paths everywhere, and :func:`readable` and :func:`glob`
translate them only for sandbox reads. Drafts handed to the host's ssh go
where both see the same path (:func:`launch_dir`).

Outside the Flatpak every function here is the identity.
"""
from __future__ import annotations

import glob as _glob
import os
from typing import List, Optional, Sequence

_HOST_ROOT = "/run/host"
_HOST_MAPPED = ("/etc/",)


def in_flatpak() -> bool:
    return os.path.exists("/.flatpak-info")


def host_command(argv: Sequence[str]) -> List[str]:
    """*argv* run on the host. --watch-bus: the host process ends when
    sshtune does, so a stopped test never leaves an ssh behind."""
    if not in_flatpak():
        return list(argv)
    return ["flatpak-spawn", "--host", "--watch-bus", *argv]


def readable(path: str) -> str:
    """Where the sandbox reads the host file *path*."""
    if in_flatpak() and path.startswith(_HOST_MAPPED):
        return _HOST_ROOT + path
    return path


def _host_form(path: str) -> str:
    if in_flatpak() and path.startswith(_HOST_ROOT + "/"):
        candidate = path[len(_HOST_ROOT):]
        if candidate.startswith(_HOST_MAPPED):
            return candidate
    return path


def glob(pattern: str) -> List[str]:
    """``glob.glob`` of a host pattern, answered in host paths."""
    return [_host_form(path) for path in _glob.glob(readable(pattern))]


def isdir(path: str) -> bool:
    return os.path.isdir(readable(path))


def isfile(path: str) -> bool:
    return os.path.isfile(readable(path))


def launch_dir() -> Optional[str]:
    """A private folder the host sees at the same path (the sandbox's /tmp
    is its own): $XDG_RUNTIME_DIR/app/<app id>. None outside the Flatpak."""
    if not in_flatpak():
        return None
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    app_id = os.environ.get("FLATPAK_ID")
    if not runtime or not app_id:
        return None
    folder = os.path.join(runtime, "app", app_id)
    os.makedirs(folder, mode=0o700, exist_ok=True)
    return folder
