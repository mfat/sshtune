"""Typed requests and results between the editor and its backend.

Copied from SSH Pilot (api/models/connections.py); see NOTICE.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Tuple

def require_identifier(value: Any, field_name: str) -> str:
    """Validate an opaque identifier without interpreting its contents."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field_name} must be a non-empty string")
    return value


class SshConfigDraftLineState(str, Enum):
    """What OpenSSH does with one option line of an evaluated draft."""

    #: Its block applies and this line supplies the option's value.
    APPLIED = "applied"
    #: Its block applies, but an earlier line already set the option.
    SHADOWED = "shadowed"
    #: Its block applies; OpenSSH collects every value of this option.
    ACCUMULATED = "accumulated"
    #: Its block does not apply to the target.
    INACTIVE = "inactive"
    #: An ``Include`` line that was read.
    INCLUDE = "include"
    #: OpenSSH reads the option and does nothing with it: it says so itself
    #: ("Deprecated option", "Unsupported option"), naming the line.
    IGNORED = "ignored"


def _draft_text(value: Any, name: str, *, empty: bool = True) -> None:
    if type(value) is not str or "\x00" in value or (not empty and not value):
        raise ValueError(f"SSH config draft {name} is invalid")


def _draft_line(value: Any, name: str, *, minimum: int = 0) -> None:
    if type(value) is not int or value < minimum:
        raise ValueError(f"SSH config draft {name} is invalid")


@dataclass(frozen=True)
class EvaluateSshConfigDraftRequest:
    """Ask what OpenSSH would use for ``host`` if ``text`` were saved.

    ``text`` is the whole root SSH configuration as it would be written.
    ``user`` and ``port`` stand for ``ssh -l``/``-p`` on the command line.
    OpenSSH runs a ``Match exec`` command to evaluate its block, so a draft
    is not evaluated while it holds such a command that the saved
    configuration does not. ``allowed_exec`` lists, word for word, the new
    commands the user agreed to run; any other new command keeps the draft
    pending.
    """

    text: str = field(repr=False)
    host: str
    user: Optional[str] = None
    port: Optional[int] = None
    allowed_exec: Tuple[str, ...] = ()
    #: The file ``text`` is a draft of, as ``SshConfigText.files`` listed it
    #: (empty: the root). The draft of an included file is read where the
    #: root reads the file, after everything the root reads before it.
    file: str = ""

    def __post_init__(self) -> None:
        _draft_text(self.text, "text")
        _draft_text(self.file, "file")
        _draft_text(self.host, "host", empty=False)
        if self.user is not None:
            _draft_text(self.user, "user", empty=False)
        if self.port is not None and (
            type(self.port) is not int or not 1 <= self.port <= 65535
        ):
            raise ValueError("SSH config draft port is invalid")
        if type(self.allowed_exec) is not tuple:
            raise TypeError("SSH config draft allowed_exec must be a tuple")
        for command in self.allowed_exec:
            _draft_text(command, "allowed exec command", empty=False)


@dataclass(frozen=True)
class SshConfigDraftValue:
    """One ``keyword value`` pair: a line of ``ssh -G``."""

    key: str
    value: str

    def __post_init__(self) -> None:
        _draft_text(self.key, "key", empty=False)
        _draft_text(self.value, "value")


@dataclass(frozen=True)
class SshConfigDraftSource:
    """The line that supplies an option's value.

    ``file`` is empty for a line of the draft itself, else the file OpenSSH
    read it from (an included file or the system-wide configuration).
    ``block`` is the header of the block holding the line, empty above every
    block.
    """

    key: str
    file: str
    line: int
    block: str
    #: Named by sshtune's own reading of the files rather than confirmed
    #: by OpenSSH's answer (which blocks of the draft apply): the value is
    #: OpenSSH's either way; which line it comes from is sshtune's reading.
    inferred: bool = False

    def __post_init__(self) -> None:
        _draft_text(self.key, "source key", empty=False)
        _draft_text(self.file, "source file")
        _draft_text(self.block, "source block")
        _draft_line(self.line, "source line", minimum=1)


@dataclass(frozen=True)
class SshConfigDraftLine:
    """The state of one option line of the draft.

    For ``SHADOWED``, ``decided_file``/``decided_line``/``decided_block``
    name the earlier line that set the option (as in
    :class:`SshConfigDraftSource`); otherwise they are empty and 0.
    """

    line: int
    state: SshConfigDraftLineState
    decided_file: str = ""
    decided_line: int = 0
    decided_block: str = ""

    def __post_init__(self) -> None:
        _draft_line(self.line, "line", minimum=1)
        if not isinstance(self.state, SshConfigDraftLineState):
            raise TypeError("SSH config draft line state is invalid")
        _draft_text(self.decided_file, "decided file")
        _draft_text(self.decided_block, "decided block")
        _draft_line(self.decided_line, "decided line")


@dataclass(frozen=True)
class SshConfigDraftInclude:
    """The files one ``Include`` line of the draft reads, in order."""

    line: int
    files: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _draft_line(self.line, "include line", minimum=1)
        if type(self.files) is not tuple:
            raise TypeError("SSH config draft include files must be a tuple")
        for path in self.files:
            _draft_text(path, "include file", empty=False)


@dataclass(frozen=True)
class SshConfigDraftError:
    """A line OpenSSH rejects. ``file`` is empty for the draft itself;
    ``line`` is 0 when OpenSSH names none. ``diagnostic`` is OpenSSH's own
    text, shown as it is and never interpreted."""

    file: str
    line: int
    diagnostic: str

    def __post_init__(self) -> None:
        _draft_text(self.file, "error file")
        _draft_text(self.diagnostic, "error diagnostic")
        _draft_line(self.line, "error line")


@dataclass(frozen=True)
class SshConfigDraftEvaluation:
    """What OpenSSH resolves for a host from a draft root configuration.

    The draft is evaluated the way a launch reads the saved file: with the
    system-wide configuration when the root is the user's own
    ``~/.ssh/config`` (``system_config`` names it, empty when it is not
    read), and with ``Include`` lines read where OpenSSH reads them.

    ``pending_exec`` is not empty when the evaluation would run ``Match
    exec`` commands that are not trusted, each listed word for word:
    nothing was evaluated. ``blocked_exec`` is not empty when every such
    command is trusted but this evaluation was not one that may run them
    (one made in the background, or to save): nothing was evaluated
    either, and nothing ran. ``errors`` is not empty when OpenSSH rejects
    the draft.
    Otherwise ``values`` is ``ssh -G`` for the host, ``defaults`` the
    keywords whose value is OpenSSH's built-in one, ``matched_blocks`` the
    header lines of the ``Host``/``Match`` blocks of the draft that apply,
    ``lines`` the state of each option line, ``sources`` the line supplying
    each option, and ``includes`` what each ``Include`` line read.
    """

    values: Tuple[SshConfigDraftValue, ...] = ()
    defaults: Tuple[str, ...] = ()
    matched_blocks: Tuple[int, ...] = ()
    lines: Tuple[SshConfigDraftLine, ...] = ()
    sources: Tuple[SshConfigDraftSource, ...] = ()
    includes: Tuple[SshConfigDraftInclude, ...] = ()
    errors: Tuple[SshConfigDraftError, ...] = ()
    pending_exec: Tuple[str, ...] = ()
    blocked_exec: Tuple[str, ...] = ()
    system_config: str = ""
    #: False when sshtune could not work out where every value comes from
    #: (a file it could not walk): sources then miss some options, and the
    #: window says so instead of leaving them blank as if there were none.
    sources_complete: bool = True
    #: Keywords the command line sets (``user`` for ``-l``, ``port`` for
    #: ``-p``): no line is their source; a ``SHADOWED`` line with
    #: ``decided_line`` 0 lost to the command line.
    command_line: Tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name, kind in (
            ("values", SshConfigDraftValue),
            ("lines", SshConfigDraftLine),
            ("sources", SshConfigDraftSource),
            ("includes", SshConfigDraftInclude),
            ("errors", SshConfigDraftError),
        ):
            items = getattr(self, name)
            if type(items) is not tuple or any(type(item) is not kind for item in items):
                raise TypeError(f"SSH config draft {name} is invalid")
        for name in ("defaults", "pending_exec", "blocked_exec", "command_line"):
            items = getattr(self, name)
            if type(items) is not tuple:
                raise TypeError(f"SSH config draft {name} must be a tuple")
            for item in items:
                _draft_text(item, name, empty=False)
        if type(self.matched_blocks) is not tuple:
            raise TypeError("SSH config draft matched_blocks must be a tuple")
        for line in self.matched_blocks:
            _draft_line(line, "matched block", minimum=1)
        _draft_text(self.system_config, "system config")
        if type(self.sources_complete) is not bool:
            raise TypeError("SSH config draft sources_complete must be a boolean")

    @property
    def evaluated(self) -> bool:
        """OpenSSH accepted the draft and resolved the host."""
        return not self.errors and not self.pending_exec and not self.blocked_exec


@dataclass(frozen=True)

class SshConfigFileRef:
    """One file of the SSH configuration: the root, or a file it reads
    through ``Include``.

    ``file`` is how the file is asked for (``get_ssh_config_text``,
    ``SaveSshConfigTextRequest``, ``EvaluateSshConfigDraftRequest``): empty
    for the root, otherwise a name the store gave out. It is never a path
    of the client's choosing: the store answers only for the names it
    listed, the files its own reading of the configuration reached.
    """

    file: str
    display_name: str
    writable: bool

    def __post_init__(self) -> None:
        if type(self.file) is not str or "\x00" in self.file:
            raise ValueError("SSH config file name must be safe text")
        if type(self.display_name) is not str or not self.display_name.strip():
            raise ValueError("SSH config display name must be a non-empty string")
        if type(self.writable) is not bool:
            raise TypeError("SSH config writable must be a boolean")


@dataclass(frozen=True)
class SshConfigText:
    """The text of one SSH config file plus editor metadata.

    The backend is opened on one root and
    never accepts a filesystem path from the client. ``display_name`` is the
    computed display label (home-collapsed); ``writable`` reflects
    whether the hardened atomic write path can replace the file.

    ``file`` names the file the text is of (empty: the root) and ``files``
    lists every file of the configuration, the root first: see
    :class:`SshConfigFileRef`. ``revision`` is of the whole configuration,
    whichever file was asked for.
    """

    text: str = field(repr=False)
    revision: str
    display_name: str
    writable: bool
    file: str = ""
    files: Tuple[SshConfigFileRef, ...] = ()

    def __post_init__(self) -> None:
        if type(self.text) is not str or "\x00" in self.text:
            raise ValueError("SSH config text must be safe text")
        require_identifier(self.revision, "SSH config revision")
        if type(self.display_name) is not str or not self.display_name.strip():
            raise ValueError("SSH config display name must be a non-empty string")
        if type(self.writable) is not bool:
            raise TypeError("SSH config writable must be a boolean")
        if type(self.file) is not str or "\x00" in self.file:
            raise ValueError("SSH config file name must be safe text")
        if type(self.files) is not tuple or any(
            type(item) is not SshConfigFileRef for item in self.files
        ):
            raise TypeError("SSH config files must be a tuple of SshConfigFileRef")


@dataclass(frozen=True)
class SaveSshConfigTextRequest:
    """Optimistic raw-text replacement of one SSH config file.

    ``expected_revision`` is the revision returned by the preceding load;
    the store rejects the save when any participating config file changed
    since the editor loaded it. ``file`` names the file to replace as
    ``SshConfigText.files`` listed it (empty: the root); a name the
    configuration no longer reads is refused.
    """

    text: str = field(repr=False)
    expected_revision: str
    file: str = ""

    def __post_init__(self) -> None:
        if type(self.text) is not str or "\x00" in self.text:
            raise ValueError("SSH config text must be safe text")
        require_identifier(self.expected_revision, "expected SSH config revision")
        if type(self.file) is not str or "\x00" in self.file:
            raise ValueError("SSH config file name must be safe text")


# -- Ásbrú import -----------------------------------------------------------
