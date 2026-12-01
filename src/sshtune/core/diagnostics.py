"""Problems with a configuration that ``ssh`` itself would complain about,
found by reading the files (nothing is run). GTK-free: the window and
``sshtune lint`` share it. Each finding is a code and a place; the wording
is the GUI's (:mod:`sshtune.gtk.advanced_config_messages`) or the CLI's.

What OpenSSH does, verified with OpenSSH 10.2 (Ubuntu build):

* It refuses ("Bad owner or permissions") a configuration file owned by
  another user (not root) or writable by others. That applies to the
  default ``~/.ssh/config`` and to every file reached through ``Include``,
  also under ``-F``; the file named with ``-F`` itself is not checked.
* Group-writable is refused upstream; Debian and Ubuntu allow it when the
  group is the user's own private group. So it is a warning.
* A private key readable by others is refused when it is offered
  ("UNPROTECTED PRIVATE KEY FILE"); a missing key file is skipped with a
  message.
* An ``Include`` that matches no file is silently skipped.
"""
from __future__ import annotations

import os
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import List, Optional, Sequence, Tuple

from ..platform import flatpak
from ..platform.paths import openssh_user_dir
from .advanced_config_fields import KEY_MISSING, KEY_OPEN, key_file_status
from .ssh_config_blocks import scan_blocks
from .ssh_config_document import include_patterns
from .ssh_config_effective import expand_ssh_tokens

ERROR = "error"
WARNING = "warning"

#: Codes. ``subject`` names what the finding is about (a path, a pattern).
CONFIG_FOREIGN_OWNER = "config_foreign_owner"      # error
CONFIG_WORLD_WRITABLE = "config_world_writable"    # error
CONFIG_GROUP_WRITABLE = "config_group_writable"    # warning
INCLUDE_NO_MATCH = "include_no_match"              # warning
KEY_FILE_MISSING = "key_file_missing"              # warning
KEY_FILE_OPEN = "key_file_open"                    # error

_SEVERITY = {
    CONFIG_FOREIGN_OWNER: ERROR,
    CONFIG_WORLD_WRITABLE: ERROR,
    CONFIG_GROUP_WRITABLE: WARNING,
    INCLUDE_NO_MATCH: WARNING,
    KEY_FILE_MISSING: WARNING,
    KEY_FILE_OPEN: ERROR,
}


@dataclass(frozen=True)
class Finding:
    code: str
    file: str           # the configuration file it is in (absolute)
    line: int           # 0: about the file itself
    subject: str = ""

    @property
    def severity(self) -> str:
        return _SEVERITY[self.code]


def _permission_findings(path: Path) -> List[Finding]:
    if os.name == "nt":
        return []                       # ACLs: OpenSSH for Windows checks those
    try:
        info = os.stat(path)
    except OSError:
        return []
    found = []
    if info.st_uid not in (0, os.getuid()):
        found.append(Finding(CONFIG_FOREIGN_OWNER, str(path), 0, str(path)))
    if info.st_mode & stat.S_IWOTH:
        found.append(Finding(CONFIG_WORLD_WRITABLE, str(path), 0, str(path)))
    elif info.st_mode & stat.S_IWGRP:
        found.append(Finding(CONFIG_GROUP_WRITABLE, str(path), 0, str(path)))
    return found


def _include_unmatched(value: str, base_dir: str) -> List[str]:
    """The patterns of an ``Include`` value that match nothing. A pattern
    known only when connecting (a host token, an unset variable) is not
    judged."""
    try:
        patterns = include_patterns(f"Include {value}") or []
    except ValueError:
        return []                       # OpenSSH reports a bad Include itself
    unmatched = []
    for pattern in patterns:
        expanded = os.path.expanduser(os.path.expandvars(expand_ssh_tokens(pattern)))
        if "%" in expanded or "$" in expanded:
            continue
        if not os.path.isabs(expanded):
            expanded = os.path.join(base_dir, expanded)
        if not flatpak.glob(os.path.abspath(expanded)):
            unmatched.append(pattern)
    return unmatched


def find_problems(
    files: Sequence[Path], *, root_checked: bool, texts: Optional[dict] = None
) -> Tuple[Finding, ...]:
    """The findings for *files* (the root first). *root_checked*: OpenSSH
    checks the root's permissions (it is ``~/.ssh/config`` read without
    ``-F``). *texts* maps a path to its text when it differs from the disk
    (an unsaved draft); other files are read."""
    base_dir = str(openssh_user_dir())
    found: List[Finding] = []
    for index, path in enumerate(files):
        path = Path(path)
        if index > 0 or root_checked:
            found.extend(_permission_findings(path))
        text = (texts or {}).get(str(path))
        if text is None:
            try:
                text = path.read_bytes().decode("utf-8")
            except (OSError, UnicodeError):
                continue
        for block in scan_blocks(text):
            for item in block.lines:
                if item.keyword == "include":
                    for pattern in _include_unmatched(item.value, base_dir):
                        found.append(Finding(INCLUDE_NO_MATCH, str(path), item.line, pattern))
                elif item.keyword in ("identityfile", "certificatefile"):
                    value = item.value.strip()
                    if not value or value.lower() == "none":
                        continue
                    bare = value.strip('"')
                    if not (os.path.isabs(bare) or bare.startswith("~/")):
                        continue        # relative: depends on where ssh runs
                    status = key_file_status(value)
                    if status.state == KEY_MISSING:
                        found.append(Finding(KEY_FILE_MISSING, str(path), item.line,
                                             status.path or value))
                    elif status.state == KEY_OPEN and item.keyword == "identityfile":
                        found.append(Finding(KEY_FILE_OPEN, str(path), item.line,
                                             status.path or value))
    return tuple(found)
