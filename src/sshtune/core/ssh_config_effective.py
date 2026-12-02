"""GTK-free reading of OpenSSH configuration: Include discovery, which
file a launch reads, OpenSSH's error messages, and the walk that names the
line behind a value (:func:`earlier_directives`)."""

from __future__ import annotations

import functools
import glob
import getpass
import logging
import os
import re
import socket
from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Sequence, Set, Union

from ..platform import flatpak
from ..platform.paths import (
    direct_f_workaround_for_unmapped_user_ssh_config,
    include_base_dir,
    is_openssh_user_config,
    openssh_user_dir,
)
from .ssh_config_document import (
    SSHConfigDocument,
    _split_keyword,
    include_patterns,
    split_config_lines,
    split_host_tokens,
)

logger = logging.getLogger(__name__)

_PATH_DIRECTIVES = frozenset(
    {
        "identityfile",
        "certificatefile",
        "identityagent",
        "pkcs11provider",
        "securitykeyprovider",
        "controlpath",
        "userknownhostsfile",
        "globalknownhostsfile",
        "xauthlocation",
        "revokedhostkeys",
        "include",
    }
)
_TOKEN_RE = re.compile(r"%(.)")


def expand_ssh_tokens(value: str) -> str:
    """Expand host-independent OpenSSH tokens used by Include paths."""
    if not value or "%" not in value:
        return value
    try:
        user = getpass.getuser()
    except Exception:
        user = ""
    try:
        hostname = socket.gethostname()
    except Exception:
        hostname = ""
    mapping = {
        "%": "%",
        "d": os.path.expanduser("~"),
        "u": user,
        "i": str(os.getuid()) if hasattr(os, "getuid") else "",
        "l": hostname,
        "L": hostname.split(".", 1)[0],
    }
    return _TOKEN_RE.sub(lambda match: mapping.get(match.group(1), match.group(0)), value)


@dataclass(frozen=True)
class SSHConfigPathDiscovery:
    """Resolved SSH inputs and filesystem paths needed to rediscover them."""

    files: tuple[str, ...]
    watch_paths: FrozenSet[str]
    unreadable_paths: FrozenSet[str]


def _watch_parent_for_pattern(pattern: str) -> str:
    candidate = pattern
    while glob.has_magic(candidate):
        parent = os.path.dirname(candidate)
        if parent == candidate:
            break
        candidate = parent
    if not candidate or glob.has_magic(candidate):
        candidate = os.path.dirname(pattern) or "."
    return os.path.abspath(candidate)


def discover_ssh_config_paths(
    main_path: str, *, max_depth: int = 32, as_openssh: bool = False
) -> SSHConfigPathDiscovery:
    """Resolve the Include graph and retain parents for future glob matches.

    A relative ``Include`` is resolved where the app looks for it (see
    :func:`sshtune.platform.paths.include_base_dir`). With *as_openssh* it is
    resolved where OpenSSH looks, ``~/.ssh``, wherever the root file lives.
    """
    resolved: List[str] = []
    visited: Set[str] = set()
    watch_paths: Set[str] = set()
    unreadable_paths: Set[str] = set()
    root_absolute = os.path.abspath(os.path.expanduser(os.path.expandvars(main_path)))

    def resolve(path: str, depth: int, stack: List[str]) -> None:
        absolute = os.path.abspath(os.path.expanduser(os.path.expandvars(path)))
        watch_paths.add(absolute)
        if absolute in stack:
            logger.warning("Include cycle detected: %s -> %s", " -> ".join(stack), absolute)
            return
        if depth > max_depth:
            logger.warning("Maximum include depth (%d) exceeded at %s", max_depth, absolute)
            return
        if absolute in visited:
            return
        try:
            with open(flatpak.readable(absolute), encoding="utf-8", newline="") as handle:
                lines = split_config_lines(handle.read())
        except (OSError, UnicodeError) as exc:
            logger.warning("Cannot read SSH config include %s: %s", absolute, exc)
            if os.path.exists(absolute):
                unreadable_paths.add(absolute)
            return
        visited.add(absolute)
        resolved.append(absolute)
        if as_openssh:
            base_dir = str(openssh_user_dir())
        else:
            base_dir = include_base_dir(root_absolute, absolute)
        stack.append(absolute)
        for raw_line in lines:
            try:
                patterns = include_patterns(raw_line)
            except ValueError:
                continue
            if patterns is None:
                continue
            for pattern in patterns:
                expanded = os.path.expanduser(
                    os.path.expandvars(expand_ssh_tokens(pattern))
                )
                if not os.path.isabs(expanded):
                    expanded = os.path.abspath(os.path.join(base_dir, expanded))
                else:
                    expanded = os.path.abspath(expanded)
                if glob.has_magic(expanded):
                    watch_paths.add(_watch_parent_for_pattern(expanded))
                else:
                    watch_paths.add(expanded)
                    watch_paths.add(os.path.dirname(expanded) or ".")
                for matched in sorted(flatpak.glob(expanded)):
                    if flatpak.isdir(matched):
                        watch_paths.add(os.path.abspath(matched))
                        for child in sorted(flatpak.glob(os.path.join(matched, "*"))):
                            resolve(child, depth + 1, stack)
                    else:
                        resolve(matched, depth + 1, stack)
        stack.pop()

    resolve(main_path, 1, [])
    return SSHConfigPathDiscovery(
        files=tuple(resolved),
        watch_paths=frozenset(watch_paths),
        unreadable_paths=frozenset(unreadable_paths),
    )


def openssh_reachable_files(root_path: str) -> FrozenSet[str]:
    """The files ``ssh -F <root_path>`` reads: the root and what it includes.

    Differs from what the app loads only for a root outside ``~/.ssh`` that
    uses a relative ``Include``: the app finds the file next to the root,
    OpenSSH looks in ``~/.ssh`` and does not. A host declared in such a file
    cannot be resolved through the root.
    """
    try:
        return frozenset(
            discover_ssh_config_paths(str(root_path), as_openssh=True).files
        )
    except Exception:
        logger.debug("Could not resolve what OpenSSH reads", exc_info=True)
        return frozenset()


def trusted_default_user_ssh_config_owner(config_path: str) -> bool:
    """Whether ``stat()`` shows a user or root owner for *config_path*.

    This checks **only** the owning user id (``st_uid``), not permission bits.
    OpenSSH also rejects group/world-writable configs; that policy is left to
    OpenSSH itself.  Flatpak and similar sandboxes can report root-owned host
    files as UID 65534 (``nfsnobody``), which makes plain ``ssh host`` reject
    the default ``~/.ssh/config`` path even though the file is readable.

    On Windows there is no POSIX UID model and ``os.geteuid`` is unavailable,
    so the default user config is always treated as trusted for launch-file
    selection (plain ``ssh host`` without ``-F``).
    """
    if not hasattr(os, "geteuid"):
        return True
    try:
        owner = os.stat(config_path).st_uid
    except OSError:
        return True
    return owner in (0, os.geteuid())


def launch_config_file(
    root_path, source_path=None, *, cache: Optional["ConfigScanCache"] = None
) -> Optional[str]:
    """The ``-F`` argument for resolving a saved host, or ``None`` for no ``-F``.

    ``None`` when the root is the user's own ``~/.ssh/config`` and ``stat()``
    shows a trusted owner (the user or root): plain ``ssh host`` reads that
    file and then ``/etc/ssh/ssh_config``.  When
    :func:`direct_f_workaround_for_unmapped_user_ssh_config` applies (overflow
    UID on a ``/nix/store/`` configuration inside Flatpak), the resolved path is
    returned
    for ``-F`` instead.  OpenSSH does
    not apply the default ``~/.ssh/config`` ownership check to the ``-F`` file
    itself, but it **does** check every file reached through ``Include`` — so
    the launch must pass the store-backed file directly, never wrap it in
    another config that ``Include``s it.  That workaround skips the
    system-wide ``/etc/ssh/ssh_config`` file (same tradeoff as ``ssh -F`` in a
    terminal).  Any other root is passed whole, so its
    ``Host *`` and ``Match`` blocks apply to hosts declared in included
    files too.

    *source_path* is the file that declared the host. It is passed instead
    of the root only when OpenSSH cannot reach it from the root (see
    :func:`openssh_reachable_files`); the root's own blocks then do not
    apply to that host, which is logged.
    """
    root = os.path.abspath(os.path.expanduser(str(root_path))) if root_path else ""
    source = os.path.abspath(os.path.expanduser(str(source_path))) if source_path else ""
    if root and is_openssh_user_config(root):
        if trusted_default_user_ssh_config_owner(root):
            return None
        if direct_f_workaround_for_unmapped_user_ssh_config(root):
            forced = os.path.realpath(root)
            logger.info(
                "Default ~/.ssh/config shows sandbox overflow ownership on %s; "
                "launching with -F %s (no system ssh_config)",
                root,
                forced,
            )
            return forced
        return None
    if root and os.path.isfile(root):
        reachable = (
            cache.reachable_files(root) if cache is not None
            else openssh_reachable_files(root)
        ) if source and source != root else frozenset()
        if not source or source == root or source in reachable:
            return root
        logger.warning(
            "SSH config %s is not reachable by OpenSSH from %s (a relative "
            "Include is resolved in ~/.ssh); resolving its hosts from that "
            "file alone",
            source,
            root,
        )
    if source and os.path.isfile(source):
        return source
    return None


def resolve_ssh_config_files(main_path: str, *, max_depth: int = 32) -> List[str]:
    return list(discover_ssh_config_paths(main_path, max_depth=max_depth).files)


def _safe_host_identifier(host: str) -> str:
    value = (host or "").strip()
    if not value or "\x00" in value or value.startswith("-"):
        return ""
    return value


class ConfigScanCache:
    """Each file of one configuration, read and parsed once.

    A scan over every saved host (``list_config_conflicts``) asks the same
    questions of the same files once per host; without this it re-reads and
    re-parses the whole include tree each time, which grows with the square
    of the number of hosts. Valid for one scan only: it never notices a file
    changing.
    """

    def __init__(self) -> None:
        self._files: Dict[str, List[str]] = {}
        self._documents: Dict[str, Optional[SSHConfigDocument]] = {}
        self._lines: Dict[str, Optional[list]] = {}
        self._includes: Dict[tuple, List[str]] = {}
        self._blocks: Dict[str, Dict[str, list]] = {}
        self._base_dirs: Dict[tuple, str] = {}
        self._reachable: Dict[str, FrozenSet[str]] = {}

    def reachable_files(self, root: str) -> FrozenSet[str]:
        """:func:`openssh_reachable_files`, walked once per scan."""
        if root not in self._reachable:
            self._reachable[root] = openssh_reachable_files(root)
        return self._reachable[root]

    def include_base(self, root: str, path: str) -> str:
        key = (root, path)
        if key not in self._base_dirs:
            self._base_dirs[key] = include_base_dir(root, path)
        return self._base_dirs[key]

    def config_files(self, root: str) -> List[str]:
        if root not in self._files:
            try:
                self._files[root] = resolve_ssh_config_files(root)
            except Exception:
                self._files[root] = [root]
        return self._files[root]

    def document(self, path: str) -> Optional[SSHConfigDocument]:
        if path not in self._documents:
            try:
                self._documents[path] = (
                    SSHConfigDocument.parse_file(path) if os.path.exists(path) else None
                )
            except (OSError, UnicodeDecodeError):
                self._documents[path] = None
        return self._documents[path]

    def host_blocks(self, path: str, token: str) -> list:
        """``document(path).host_blocks(token)``, from an index built once."""
        if path not in self._blocks:
            index: Dict[str, list] = {}
            document = self.document(path)
            for block in (document.host_blocks() if document is not None else ()):
                for name in dict.fromkeys(block.tokens):
                    index.setdefault(name, []).append(block)
            self._blocks[path] = index
        return self._blocks[path].get(token, [])

    def parsed_lines(self, path: str) -> Optional[list]:
        if path not in self._lines:
            self._lines[path] = _parse_walk_lines(path)
        return self._lines[path]

    def include_children(self, base_dir: str, line: str) -> List[str]:
        key = (base_dir, line)
        if key not in self._includes:
            self._includes[key] = _include_children(base_dir, line)
        return self._includes[key]


#: The probe name: OpenSSH parses every line of every file it reads whatever
#: host is asked about, so no saved host has to be involved.
_SYNTAX_PROBE_HOST = "sshtune-config-check"
#: ``<file>: line 5: Bad configuration option: x`` and, for a bad argument,
#: ``<file> line 5: Bad port 'x'.``
_SYNTAX_ERROR_RE = re.compile(r"^(?P<file>.+?):? line (?P<line>\d+): (?P<text>.+)$")


def parse_openssh_config_errors(stderr: str) -> List[Dict[str, object]]:
    """The configuration lines OpenSSH names as invalid in *stderr*.

    One entry per line it rejects, ``{"file", "line", "diagnostic"}``, in the
    order reported. ``diagnostic`` is OpenSSH's own text for the line. A
    complaint about an option given on the command line is not about the
    configuration and is left out.
    """
    found: List[Dict[str, object]] = []
    for raw_line in str(stderr or "").splitlines():
        match = _SYNTAX_ERROR_RE.match(raw_line.strip())
        if match is None:
            continue
        line = int(match.group("line"))
        path = match.group("file").strip()
        if os.name == "nt":
            # Win32-OpenSSH escapes the separators in the file it names
            # (``C:\\Users\\me\\.ssh\\config``); a Windows path never
            # holds a doubled one.
            path = path.replace("\\\\", "\\")
        if line < 1 or not path or path == "command-line":
            continue
        found.append(
            {"file": path, "line": line, "diagnostic": match.group("text").strip()}
        )
    return found


# ---------------------------------------------------------------------------
# What OpenSSH reads before a host's own block
# ---------------------------------------------------------------------------

#: Options OpenSSH collects instead of keeping the first one: an earlier block
#: adds to these and takes nothing away from the host's own lines.
#: Not ``SetEnv``: since OpenSSH 8.7 its first line is used whole and every
#: later one ignored (``SetEnv A=1`` then ``SetEnv B=2`` sets only A). Nor
#: ``PermitRemoteOpen``, the same.
ACCUMULATING_DIRECTIVES = frozenset(
    {
        "identityfile",
        "certificatefile",
        "localforward",
        "remoteforward",
        "dynamicforward",
        "sendenv",
    }
)


@functools.lru_cache(maxsize=4096)
def _host_pattern_regex(pattern: str) -> "re.Pattern[str]":
    expression = "".join(
        ".*" if char == "*" else "." if char == "?" else re.escape(char)
        for char in pattern
    )
    return re.compile(expression, flags=re.IGNORECASE)


def _host_pattern_matches(pattern: str, host: str) -> bool:
    """OpenSSH ``match_pattern``: only ``*`` and ``?`` are special."""
    return _host_pattern_regex(pattern).fullmatch(host) is not None


def _host_header_matches(tokens: Sequence[str], host: str) -> bool:
    """Whether a ``Host`` line applies to *host* (a negated match vetoes)."""
    matched = False
    for token in tokens:
        if token.startswith("!"):
            if _host_pattern_matches(token[1:], host):
                return False
        elif _host_pattern_matches(token, host):
            matched = True
    return matched


def _match_header_state(remainder: str, host: str) -> Optional[bool]:
    """``True``/``False`` when a ``Match`` line can be decided here, else ``None``.

    Only ``all`` and ``originalhost`` depend on nothing but the name given to
    ``ssh``. Every other criterion (``host``, ``user``, ``exec``, ``final``,
    ...) needs what OpenSSH resolves or runs, so the block stays undecided.
    """
    try:
        tokens = split_host_tokens(remainder)
    except Exception:
        return None
    lowered = [token.lower() for token in tokens]
    if lowered == ["all"]:
        return True
    if len(tokens) == 2 and lowered[0] == "originalhost":
        return _host_header_matches(tokens[1].split(","), host)
    return None


def _unquoted(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def _parse_walk_lines(path: str) -> Optional[list]:
    """One tuple per line: ``(number, keyword, remainder, tokens, line,
    names, block_end)``.

    For a ``Host`` line, *tokens* are its patterns and *names* their
    lower-case set when every one is a literal name (no ``*``, ``?``, ``!``),
    else None; *block_end* is the index of the next ``Host``/``Match`` line.
    A literal-only block applies to the hosts it names and to no other, so
    a walk for another host can jump straight to *block_end*. Blank lines
    and comments are dropped. None when the file cannot be read.
    """
    try:
        with open(flatpak.readable(path), encoding="utf-8", newline="") as handle:
            lines = split_config_lines(handle.read())
    except (OSError, UnicodeError):
        return None
    parsed = []
    for number, raw_line in enumerate(lines, start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        keyword, remainder = _split_keyword(line)
        tokens = None
        names = None
        if keyword == "host":
            try:
                tokens = tuple(split_host_tokens(remainder))
            except Exception:
                tokens = tuple(remainder.split())
            if not any(char in token for token in tokens for char in "*?!"):
                names = frozenset(token.lower() for token in tokens)
        parsed.append([number, keyword, remainder, tokens, line, names, 0])
    block_end = len(parsed)
    for index in range(len(parsed) - 1, -1, -1):
        parsed[index][6] = block_end
        if parsed[index][1] in ("host", "match"):
            block_end = index
    return [tuple(item) for item in parsed]


def _include_children(base_dir: str, line: str) -> List[str]:
    """The files an ``Include`` line reads, in the order OpenSSH reads them."""
    try:
        patterns = include_patterns(line) or []
    except ValueError:
        return []
    children: List[str] = []
    for pattern in patterns:
        expanded = os.path.expanduser(os.path.expandvars(expand_ssh_tokens(pattern)))
        if not os.path.isabs(expanded):
            expanded = os.path.join(base_dir, expanded)
        for matched in sorted(flatpak.glob(os.path.abspath(expanded))):
            if flatpak.isdir(matched):
                children.extend(sorted(flatpak.glob(os.path.join(matched, "*"))))
            else:
                children.append(matched)
    return children


def earlier_directives(
    host: str,
    root_path: str,
    effective: Optional[Dict[str, Union[str, List[str]]]] = None,
    *,
    max_depth: int = 32,
    new_host: bool = False,
    _whole: bool = False,
    _undecided: Optional[Set[str]] = None,
    cache: Optional[ConfigScanCache] = None,
    _without_own: bool = False,
    _applied: Optional[Dict[str, Set[int]]] = None,
    _real_of: Optional[Dict[str, str]] = None,
) -> List[Dict[str, object]]:
    """Options OpenSSH obtains for *host* before it reaches the host's own block.

    OpenSSH keeps the first value it obtains for an option. A block that
    applies to *host* and comes before the host's own ``Host`` block therefore
    decides every option it sets, whatever the own block says. This walks the
    configuration in the order OpenSSH reads it (an ``Include`` is read where
    it stands) and returns, for each such option, the first line that sets
    it::

        {"key": "user", "value": "deploy", "block": "Host *",
         "file": "/home/me/.ssh/config", "line": 3}

    ``block`` is empty for a line above every ``Host``/``Match`` line. The
    host's own blocks are those whose ``Host`` line names *host* literally;
    when there is none, nothing is "earlier" and the result is empty.

    A host may have several own blocks. Every applicable line before the
    first one is reported. A line after it, in a block that is not the
    host's (``Host *``), is reported only when a later own block sets the
    same option: OpenSSH has then already taken that line's value.

    *new_host* asks about a host that has no block yet. The app appends a
    new block at the end of the root file, so every applicable line of the
    whole configuration comes before it.

    A ``Match`` block whose criteria cannot be judged here is reported only
    when *effective* (``ssh -G`` for the host) shows the value its line sets,
    which is the evidence that it applied. Options OpenSSH accumulates are
    never reported.

    *_applied* is OpenSSH's own answer, when there is one (a draft
    evaluation's markers): real file -> header lines of its blocks that
    apply. A block of a file listed there applies exactly when its line is
    listed, whatever its header says to this walk. *_real_of* names the
    real file of a copy the walk reads.
    """
    host = _safe_host_identifier(host)
    if not host or not root_path:
        return []
    root = os.path.abspath(os.path.expanduser(str(root_path)))
    # OpenSSH resolves a relative Include of the system-wide file, and of
    # every file it includes, next to that file (/etc/ssh), not in ~/.ssh.
    system = openssh_system_config()
    system_base = (
        os.path.dirname(root)
        if system and os.path.abspath(system) == root else None
    )
    host_lower = host.lower()
    found: Dict[str, Dict[str, object]] = {}
    seen_keys: Set[str] = set()
    reached_own = False
    # After the first own block: the first non-own line per option, kept in
    # case a later own block sets that option too.
    pending: Dict[str, Dict[str, object]] = {}
    own_keys: Set[str] = set()

    from .keywords import canonical_keyword

    def effective_value(key: str) -> str:
        value = (effective or {}).get(key)
        if isinstance(value, list):
            value = value[0] if value else ""
        return str(value or "").strip()

    def verdict(absolute: str, number: int) -> Optional[bool]:
        """OpenSSH's answer for the block at *number*, if it gave one."""
        if _applied is None:
            return None
        real = os.path.abspath((_real_of or {}).get(absolute, absolute))
        lines = _applied.get(real)
        return None if lines is None else number in lines

    def walk(
        path: str, active: Optional[bool], block: str, own: bool, depth: int, stack
    ) -> None:
        nonlocal reached_own
        absolute = os.path.abspath(path)
        if depth > max_depth or absolute in stack:
            return
        lines = (
            cache.parsed_lines(absolute) if cache is not None
            else _parse_walk_lines(absolute)
        )
        if lines is None:
            return
        base_dir = system_base or (
            cache.include_base(root, absolute) if cache is not None
            else include_base_dir(root, absolute)
        )
        stack = stack + [absolute]
        index = 0
        while index < len(lines):
            number, keyword, remainder, tokens, line, names, block_end = lines[index]
            index += 1
            if keyword == "host":
                if names is not None and host_lower not in names:
                    # Names other hosts only: nothing in it applies.
                    # (No label: the next header replaces it before any use.)
                    own = False
                    active = False
                    index = block_end
                    continue
                own = (not _whole or _without_own) and any(
                    token.lower() == host_lower for token in tokens
                )
                if own:
                    reached_own = True
                answer = verdict(absolute, number)
                active = True if own else (
                    answer if answer is not None else _host_header_matches(tokens, host)
                )
                block = "Host " + remainder.strip()
                continue
            if keyword == "match":
                own = False
                answer = verdict(absolute, number)
                active = answer if answer is not None else _match_header_state(remainder, host)
                block = "Match " + remainder.strip()
                continue
            if active is False:
                continue
            if keyword == "include":
                children = (
                    cache.include_children(base_dir, line) if cache is not None
                    else _include_children(base_dir, line)
                )
                for child in children:
                    walk(child, active, block, own, depth + 1, stack)
                continue
            if keyword in ACCUMULATING_DIRECTIVES:
                continue
            if not keyword.isalnum():
                # Not an option name (a stray "*"): OpenSSH rejects the line.
                continue
            value = _unquoted(remainder)
            if not value:
                continue
            if own and _without_own:
                continue  # as if the host's own blocks set nothing
            # Spellings OpenSSH reads as one setting are one setting here:
            # the first line wins whatever it is called. The entry keeps the
            # keyword as written.
            setting = canonical_keyword(keyword)
            if own:
                if setting in seen_keys:
                    # Something before this line set it first. When that was
                    # a line after the first own block, it beats this one.
                    if setting in pending and setting not in own_keys:
                        found[setting] = pending.pop(setting)
                    continue
                seen_keys.add(setting)
                own_keys.add(setting)
                continue
            if setting in seen_keys:
                continue
            if active is None:
                # Undecided Match block: believed only on OpenSSH's evidence
                # (ssh -G prints the current spelling).
                if effective_value(setting).lower() != value.lower():
                    continue
                if _undecided is not None:
                    _undecided.add(keyword)
            seen_keys.add(setting)
            entry = {
                "key": keyword,
                "value": value,
                "block": block,
                "file": absolute,
                "line": number,
            }
            if reached_own and not _without_own:
                pending[setting] = entry
            else:
                found[setting] = entry

    walk(root, True, "", False, 1, [])
    if not reached_own and not new_host and not _whole:
        return []
    return [found[key] for key in sorted(found)]


_YES_NO_LIKE = frozenset({"yes", "no", "ask", "confirm", "none"})


#: A value no one configures, per option :func:`launch_configured_directives`
#: can ask OpenSSH about. Only the keepalive pair needs asking: it is what the
#: app fills in when the configuration sets nothing.
_UNSET_PROBE_SENTINELS = {
    "serveraliveinterval": "86399",
    "serveralivecountmax": "86399",
}


def openssh_system_config() -> Optional[str]:
    """The system-wide file ``ssh`` reads after the user's, if it exists.

    ``-F`` makes OpenSSH skip it, so a launch that has to pass ``-F`` (a
    rewritten copy of the user's configuration) appends it by hand. The file
    sits in the ``etc/ssh`` of the prefix the ``ssh`` binary was built for:
    ``/etc/ssh`` for a system ``/usr/bin/ssh``, ``/opt/homebrew/etc/ssh``
    for Homebrew, ``/app/etc/ssh`` inside the Flatpak, and
    ``%PROGRAMDATA%\\ssh`` on Windows.
    """
    import shutil

    candidates: List[str] = []
    if flatpak.in_flatpak():
        # The host's file, read through /run/host/etc: the runtime's own
        # /etc/ssh is not what the user's ssh reads.
        return "/etc/ssh/ssh_config" if flatpak.isfile("/etc/ssh/ssh_config") else None
    if os.name == "nt":
        program_data = os.environ.get("PROGRAMDATA")
        if program_data:
            candidates.append(os.path.join(program_data, "ssh", "ssh_config"))
    else:
        binary = shutil.which("ssh")
        if binary:
            prefix = os.path.dirname(os.path.dirname(os.path.realpath(binary)))
            if prefix not in ("/", "/usr"):
                candidates.append(os.path.join(prefix, "etc", "ssh", "ssh_config"))
        candidates.append("/etc/ssh/ssh_config")
    for candidate in candidates:
        if os.path.isfile(candidate):
            return candidate
    return None
