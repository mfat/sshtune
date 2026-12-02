"""Evaluate an unsaved root SSH configuration with OpenSSH itself.

sshtune shows, for a target host, what OpenSSH would use if the draft were
saved. The answer has to be the one ``ssh`` would get from the saved file,
so the draft is read in that context:

* **System-wide configuration.** A launch from the user's ``~/.ssh/config``
  passes no ``-F``, and OpenSSH then reads ``/etc/ssh/ssh_config`` after it.
  A draft can only be handed over with ``-F``, which skips that file, so it
  is appended by hand, read last and unconditionally (``Match all`` +
  ``Include``). Any other root is read by ``ssh -F <root>``, which never
  sees the system file; neither does its draft.
* **Include.** Every file the draft reads is copied, once, into a private
  snapshot (:mod:`sshtune.core.ssh_config_snapshot`), and each ``Include``
  names the copies, in the order OpenSSH reads them: the commands are
  checked in, and OpenSSH reads, the same text. Relative ``Include`` paths
  resolve in ``~/.ssh`` (with ``-F`` as with the default file), and in the
  system-wide file's folder for its own.

Nothing here decides whether a block applies or which value wins: both come
from ``ssh -G``. Which blocks of the draft apply is asked with a second
query that plants a ``SendEnv`` marker in each block (OpenSSH collects
``SendEnv``, so every block that applies reports its marker). The walk that
names the line behind each value follows those answers. The same query's
copy gives every line of most options a value of its own
(:mod:`sshtune.core.ssh_config_tags`), so OpenSSH's answer also names the
lines it used; the walk's rules decide only for the rest (yes/no options,
``Hostname``, ``User``, ``none``).

``ssh -G`` runs ``Match exec`` commands. Nothing is evaluated while any
command the evaluation would run is untrusted, saved ones included: see
:func:`evaluation_commands` and :mod:`sshtune.core.trust`.

The queries can be slow (DNS canonicalization, a ``Match exec`` command), and
the window asks again on every edit. An evaluation therefore has one time
budget for all its queries and can be abandoned: *cancelled* is polled while
OpenSSH runs, and a superseded evaluation kills its ``ssh`` at once.
"""
from __future__ import annotations

import os
import re
import logging
import secrets
import signal
import subprocess
import sys
import tempfile
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Set, Tuple

from ..models import (
    EvaluateSshConfigDraftRequest,
    SshConfigDraftError,
    SshConfigDraftEvaluation,
    SshConfigDraftInclude,
    SshConfigDraftLine,
    SshConfigDraftLineState,
    SshConfigDraftSource,
    SshConfigDraftValue,
)
from ..platform.paths import openssh_user_dir
from ..platform import flatpak
from ..platform.appimage_env import host_environment
from ..platform.process import hidden_console_kwargs
from .ssh_config_blocks import GLOBAL, keyword_of, scan_blocks
from .ssh_config_document import (
    _openssh_argv_split,
    _split_keyword,
    split_config_lines,
)
from .keywords import canonical_keyword
from .ssh_config_snapshot import ConfigSnapshot, SnapshotError, take_snapshot
from .ssh_config_tags import Tagger
from .ssh_config_effective import (
    ACCUMULATING_DIRECTIVES,
    _include_children,
    _safe_host_identifier,
    earlier_directives,
    launch_config_file,
    openssh_system_config,
    parse_openssh_config_errors,
)

#: Seconds one evaluation may spend in OpenSSH, all its queries together.
_EVALUATION_BUDGET = 10.0
_POLL_SECONDS = 0.05

#: Options that fill one slot: OpenSSH uses whichever it obtains first and
#: ignores the other from then on.
_SHARED_SLOTS = {"proxyjump": "proxy", "proxycommand": "proxy"}


class DraftEvaluationCancelled(Exception):
    """The evaluation was abandoned: a newer draft took its place."""


def _slot(setting: str, value: str = "") -> str:
    """The place a line of *setting* with *value* takes: the first line to
    take a place decides it.

    ProxyJump and ProxyCommand share one, except ``ProxyJump none``: it
    stops a later ProxyJump but not a later ProxyCommand (OpenSSH 9.6 and
    10.2: ``ProxyJump none`` then ``ProxyCommand nc %h %p`` uses ``nc``;
    macOS's 9.9p2 does not). This rule decides only where tags cannot:
    otherwise the installed ssh's answer names the line."""
    if setting == "proxyjump" and _unquote(value).strip().lower() == "none":
        return "proxyjump"
    return _SHARED_SLOTS.get(setting, setting)


def _winner(winners: Dict[str, "SshConfigDraftSource"], setting: str):
    """The line that already decided *setting*, if any."""
    found = winners.get(_SHARED_SLOTS.get(setting, setting))
    if found is None and setting == "proxyjump":
        found = winners.get("proxyjump")         # a ProxyJump none
    return found


def _unquote(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        return value[1:-1]
    return value

# keyword (possibly quoted), then its argument
_CONFIG_LINE_RE = re.compile(r'^("[^"]*"|[^\s=]+)(?:\s*=\s*|\s+|$)(.*)$', re.DOTALL)


logger = logging.getLogger(__name__)

# -- Match exec ---------------------------------------------------------------

#: Match criteria that take no argument; every other one takes exactly one.
_MATCH_NO_ARGUMENT = frozenset({"all", "canonical", "final"})
_INCLUDE_DEPTH = 16


def _match_exec(remainder: str) -> List[str]:
    """The commands of the ``exec`` criteria on one ``Match`` line.

    The line is read criterion by criterion, as OpenSSH reads it, so that an
    argument which happens to be the word ``exec`` (``Match host exec``) is
    not mistaken for the criterion.
    """
    try:
        words = _openssh_argv_split(remainder)
    except ValueError:
        words = remainder.split()
    commands: List[str] = []
    index = 0
    while index < len(words):
        name, separator, attached = words[index].partition("=")
        name = name.lower().lstrip("!")
        index += 1
        if name in _MATCH_NO_ARGUMENT:
            continue
        if separator:
            argument = attached
        elif index < len(words):
            argument = words[index]
            index += 1
        else:
            break
        if name == "exec":
            commands.append(argument)
    return commands


def exec_commands(
    text: str, *, follow_includes: bool = False, base_dir: Optional[str] = None
) -> Tuple[str, ...]:
    """The commands of every ``Match ... exec`` criterion in *text*.

    With *follow_includes*, also those in the files its ``Include`` lines
    read (and theirs): a draft that adds an Include brings that file's
    commands with it. Relative ``Include`` paths resolve in *base_dir*:
    ``~/.ssh`` for a user configuration (the default), the file's own
    folder for the system-wide one.
    """
    include_base = base_dir or str(openssh_user_dir())
    commands: List[str] = []
    seen: Set[str] = set()

    def scan(body: str, depth: int) -> None:
        for raw in split_config_lines(body or ""):
            keyword = keyword_of(raw)
            if not keyword:
                continue
            stripped = raw.strip()
            match = _CONFIG_LINE_RE.match(stripped)
            remainder = match.group(2) if match else ""
            if keyword == "match":
                commands.extend(_match_exec(remainder))
            elif keyword == "include" and follow_includes and depth < _INCLUDE_DEPTH:
                for path in _include_children(include_base, f"Include {remainder}"):
                    path = os.path.abspath(path)
                    if path in seen:
                        continue
                    seen.add(path)
                    try:
                        with open(flatpak.readable(path), encoding="utf-8", newline="") as handle:
                            scan(handle.read(), depth + 1)
                    except (OSError, UnicodeError):
                        continue

    scan(text, 0)
    return tuple(commands)


def evaluation_commands(text: str, context: "DraftContext") -> Tuple[str, ...]:
    """Every ``Match exec`` command OpenSSH may run to evaluate the draft
    *text* in *context*: in the draft, every file it includes, the root
    and its includes when the draft is of another file, and the
    system-wide file and its includes when a launch reads it. Read from
    one snapshot (:mod:`sshtune.core.ssh_config_snapshot`): the text
    OpenSSH is then given.

    It errs on the side of asking: a command that would not run after all
    (a block that does not apply) is still listed. Missing one would run a
    command nobody agreed to. Raises :class:`SnapshotError` when the files
    cannot be read as OpenSSH reads them.
    """
    return context.snapshot(text).commands()


def untrusted_commands(
    text: str, context: "DraftContext", trusted: Sequence[str] = ()
) -> Tuple[str, ...]:
    """The commands of :func:`evaluation_commands` not in *trusted*.

    Trust is to a command word for word, saved commands included: a file
    sshtune opens has not been checked by anyone, so what it would run is
    asked about like a command just typed. An edited command is a new one.
    """
    allowed = set(trusted)
    return tuple(c for c in evaluation_commands(text, context) if c not in allowed)


# -- the launch context -------------------------------------------------------

@dataclass(frozen=True)
class DraftContext:
    """How a launch would read the root configuration at *root_path*."""

    root_path: str
    #: The file the draft stands for, when it is not the root: one the root
    #: reads through ``Include``. The caller has checked that it is.
    target_path: Optional[str] = None

    @property
    def system_config(self) -> Optional[str]:
        """The system-wide file a launch reads after the root, if any.

        It is read only when the launch passes no ``-F``: the same test the
        launch itself makes (:func:`launch_config_file`).
        """
        if launch_config_file(self.root_path) is not None:
            return None
        return openssh_system_config()

    def snapshot(self, text: str) -> ConfigSnapshot:
        """Every file OpenSSH would read for the draft *text*, read once.
        Raises :class:`SnapshotError` for one that cannot be copied as
        OpenSSH would read it."""
        return take_snapshot(text, self.root_path, self.target_path, self.system_config)


def _write_private(path: str, text: str) -> None:
    descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as stream:
        stream.write(text)


def write_draft_for_launch(
    text: str, context: DraftContext, directory: str,
    snapshot: Optional[ConfigSnapshot] = None,
) -> Optional[str]:
    """Write the draft into *directory* as a launch would read it, and
    return the file to pass with ``-F``.

    The same reading :func:`evaluate_draft` asks OpenSSH about, from the
    same *snapshot* when one is given: the system-wide file after the draft
    when a launch would read it, every included file copied, and for the
    draft of an included file, the root with the draft in its place. None
    when the root does not read that file.
    """
    snapshot = snapshot or context.snapshot(text)
    if not snapshot.reaches_target:
        return None
    return snapshot.write(directory).config


class _Run:
    """One evaluation's time budget and its way out."""

    def __init__(self, cancelled: Optional[Callable[[], bool]] = None) -> None:
        self.deadline = time.monotonic() + _EVALUATION_BUDGET
        self._cancelled = cancelled

    def check(self) -> None:
        if self._cancelled is not None and self._cancelled():
            raise DraftEvaluationCancelled()


def _stop(process: "subprocess.Popen") -> None:
    """End ``ssh`` and whatever a ``Match exec`` started under it."""
    try:
        if flatpak.in_flatpak():
            # flatpak-spawn passes SIGTERM on to the host's ssh; a SIGKILL
            # would end flatpak-spawn alone and leave ssh running.
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
        elif os.name != "nt":
            os.killpg(process.pid, signal.SIGKILL)
        else:
            # Windows has no process groups to kill: ending ssh leaves what
            # a Match exec started running, holding the draft's folder.
            # taskkill /T ends the whole tree.
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=5, check=False, **hidden_console_kwargs(),
            )
            process.kill()
    except (OSError, ProcessLookupError, subprocess.SubprocessError):
        pass
    try:
        process.communicate(timeout=2)
    except Exception:
        pass


def _query(
    config_file: str,
    host: str,
    run: Optional[_Run] = None,
    *,
    user: Optional[str] = None,
    port: Optional[int] = None,
    notes: Optional[List[str]] = None,
) -> Tuple[Dict[str, List[str]], List[Tuple[str, str]], str]:
    """``ssh -G``: ``(values by keyword, ordered pairs, stderr on failure)``.

    *notes*: ask with ``-v`` and collect what OpenSSH says about the
    configuration on the way (``... line 3: Deprecated option "useroaming"``);
    its debug lines are left out of a failure's stderr."""
    run = run or _Run()
    run.check()
    command = ["ssh", "-F", config_file]
    if notes is not None:
        command.append("-v")
    if user:
        command.extend(["-l", user])
    if port is not None:
        command.extend(["-p", str(port)])
    command.extend(["-G", host])
    try:
        process = subprocess.Popen(
            flatpak.host_command(command),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            stdin=subprocess.DEVNULL,
            text=True,
            start_new_session=os.name != "nt",
            # The host's environment: in the AppImage, AppRun's GTK paths
            # are not for ssh nor for the Match exec commands it runs.
            env=host_environment(),
            **hidden_console_kwargs(),
        )
    except OSError as error:
        return {}, [], str(error)
    while True:
        try:
            stdout, stderr = process.communicate(timeout=_POLL_SECONDS)
            break
        except subprocess.TimeoutExpired:
            try:
                run.check()
            except DraftEvaluationCancelled:
                _stop(process)
                raise
            if time.monotonic() >= run.deadline:
                _stop(process)
                return {}, [], "ssh -G timed out"
    if notes is not None:
        notes.extend(stderr.splitlines())
        stderr = "\n".join(line for line in stderr.splitlines()
                           if not line.startswith("debug"))
    if process.returncode != 0:
        return {}, [], stderr.strip() or f"ssh -G exited {process.returncode}"
    values: Dict[str, List[str]] = {}
    pairs: List[Tuple[str, str]] = []
    for raw in stdout.splitlines():
        key, _separator, value = raw.strip().partition(" ")
        if not key:
            continue
        key = key.lower()
        value = value.strip()
        values.setdefault(key, []).append(value)
        pairs.append((key, value))
    return values, pairs, ""


# OpenSSH's built-in values for a host, by host name: they do not depend on
# any configuration, so one question per host is enough for a session.
_defaults_cache: "Dict[str, Dict[str, List[str]]]" = {}
_DEFAULTS_CACHE_LIMIT = 256


_ALIAS_HOST = "sshtune-alias-probe"
#: Keywords that are structure, or that decide which blocks apply.
_NOT_PROBED = frozenset({"host", "match", "include", "ignoreunknown", "tag",
                         "hostname", "user"})
_probe_baseline: Optional[Dict[str, List[str]]] = None


def _learn_aliases(texts: Sequence[str], run: "_Run") -> None:
    """What the installed ssh reads each keyword of *texts* as, for a
    keyword ``ssh -G`` does not print under its own name (an old spelling,
    which one depends on the OpenSSH version and its distribution's
    patches: SetupTimeout, RSAMinSize...). Each is asked once a session,
    with the value a line of the configuration gives it."""
    global _probe_baseline
    from .keywords import learn, learned

    asked: Dict[str, str] = {}
    for text in texts:
        for raw in split_config_lines(text or ""):
            keyword, value = _split_keyword(raw.strip())
            if (keyword and value and keyword.isalnum() and keyword not in _NOT_PROBED
                    and not learned(keyword) and keyword not in asked):
                asked[keyword] = value
    if not asked:
        return
    if _probe_baseline is None:
        values, _pairs, error = _query(os.devnull, _ALIAS_HOST, run)
        if error:
            return
        _probe_baseline = values
    baseline = _probe_baseline
    asked = {k: v for k, v in asked.items() if k not in baseline}
    with tempfile.TemporaryDirectory(prefix="sshtune-aliases-", ignore_cleanup_errors=True,
                                     dir=flatpak.launch_dir()) as directory:
        for keyword, value in asked.items():
            path = os.path.join(directory, "probe")
            _write_private(path, f"{keyword} {value}\n")
            notes: List[str] = []
            values, _pairs, failed = _query(path, _ALIAS_HOST, run, notes=notes)
            if not failed:
                learn(keyword, {key for key in set(values) | set(baseline)
                                if values.get(key) != baseline.get(key)
                                and key != "loglevel"},          # -v sets it
                      ignored=any(_IGNORED_RE.search(note) for note in notes))


def _builtin_defaults(host: str, run: "_Run") -> Dict[str, List[str]]:
    cached = _defaults_cache.get(host)
    if cached is not None:
        return cached
    values, _pairs, error = _query(os.devnull, host, run)
    if error:
        return {}
    if len(_defaults_cache) >= _DEFAULTS_CACHE_LIMIT:
        _defaults_cache.clear()
    _defaults_cache[host] = values
    return values


def _errors(stderr: str, draft_file: str, context_files: Dict[str, str]) -> Tuple[SshConfigDraftError, ...]:
    """OpenSSH's complaints, with temporary paths mapped back."""
    found: List[SshConfigDraftError] = []
    for item in parse_openssh_config_errors(stderr):
        path = str(item.get("file") or "")
        if os.path.abspath(path) == os.path.abspath(draft_file):
            path = ""
        else:
            path = context_files.get(os.path.abspath(path), path)
        found.append(SshConfigDraftError(
            file=path,
            line=int(item.get("line") or 0),
            diagnostic=str(item.get("diagnostic") or ""),
        ))
    if not found:
        diagnostic = stderr.replace(draft_file, "").strip()
        found.append(SshConfigDraftError(file="", line=0, diagnostic=diagnostic))
    return tuple(found)


def _with_probes(draft_text: str, token: str) -> Tuple[str, Dict[str, int]]:
    """The draft with a ``SendEnv`` marker under every Host/Match header.

    Returns the text and ``marker -> header line``. OpenSSH collects
    ``SendEnv`` from every block that applies, so the markers it reports
    are the blocks that apply, whatever their patterns or criteria.
    """
    lines = split_config_lines(draft_text, keepends=True)
    markers: Dict[str, int] = {}
    newline = "\r\n" if "\r\n" in draft_text else "\n"
    for block in sorted(scan_blocks(draft_text), key=lambda b: -b.line):
        if block.kind == GLOBAL:
            continue
        marker = f"SSHTUNE_PROBE_{token}_{block.line}"
        markers[marker] = block.line
        header = lines[block.line - 1]
        if not header.endswith(("\n", "\r")):
            lines[block.line - 1] = header + newline
        lines.insert(block.line, f"SendEnv {marker}{newline}")
    return "".join(lines), markers


def _effective_map(values: Dict[str, List[str]]) -> Dict[str, object]:
    return {
        key: (entries[0] if len(entries) == 1 else list(entries))
        for key, entries in values.items()
    }


def evaluate_draft(
    request: EvaluateSshConfigDraftRequest,
    context: DraftContext,
    trusted: Sequence[str] = (),
    cancelled: Optional[Callable[[], bool]] = None,
    snapshot: Optional[ConfigSnapshot] = None,
    execute: bool = False,
) -> SshConfigDraftEvaluation:
    """Resolve ``request.host`` from the draft as a launch would.

    *execute*: whether this evaluation may run the trusted ``Match exec``
    commands it needs (one the user asked for: a host picked, Run).
    Otherwise, when it needs any, nothing runs and the answer lists them
    (``blocked_exec``): consent to inspect is no consent to run them in
    the background, on every keystroke or to save.

    Nothing runs while the evaluation would run a ``Match exec`` command
    that is neither in *trusted* nor in ``request.allowed_exec``: the answer
    lists those commands (``pending_exec``) instead.

    The commands are looked for in, and OpenSSH reads, one *snapshot* of
    the files (taken here when none is given; a connection test passes the
    one it launches from): nothing changed on disk in between is read.
    A configuration that cannot be copied as OpenSSH reads it is not
    evaluated: the answer says why.

    Raises :class:`DraftEvaluationCancelled` when *cancelled* turns true
    while OpenSSH is being asked.
    """
    run = _Run(cancelled)
    system = context.system_config
    base = dict(system_config=system or "")
    host = _safe_host_identifier(request.host)
    if not host:
        return SshConfigDraftEvaluation(
            errors=(SshConfigDraftError("", 0, "invalid host name"),),
            **base,
        )
    try:
        if snapshot is None:
            snapshot = context.snapshot(request.text)
        elif not snapshot.is_of(request.text, context.target_path):
            raise SnapshotError("the snapshot is of another draft")
    except SnapshotError as error:
        return SshConfigDraftEvaluation(
            errors=(SshConfigDraftError("", 0, str(error)),), **base
        )
    if not snapshot.reaches_target:
        return SshConfigDraftEvaluation(
            errors=(SshConfigDraftError("", 0, "the SSH configuration does not read this file"),),
            **base,
        )
    commands = snapshot.commands()
    allowed = set(trusted) | set(request.allowed_exec)
    pending = tuple(command for command in commands if command not in allowed)
    if pending:
        return SshConfigDraftEvaluation(
            pending_exec=pending, **base
        )
    if commands and not execute:
        return SshConfigDraftEvaluation(blocked_exec=commands, **base)
    # After the questions of consent, which need no ssh: a configuration
    # waiting for one says so at once, however slow ssh is.
    _learn_aliases([snapshot.root_text, snapshot.target_text, snapshot.system_text,
                    *snapshot.files.values()], run)

    # A file still open on Windows (a Match exec command that outlived ssh)
    # must not turn a finished evaluation into an error.
    with tempfile.TemporaryDirectory(
        prefix="sshtune-config-draft-", ignore_cleanup_errors=True,
        dir=flatpak.launch_dir(),       # where the host's ssh can read it
    ) as directory:
        if sys.platform == "win32":
            # Python 3.13+ gives the folder an OWNER RIGHTS entry that every
            # file in it inherits; OpenSSH for Windows then refuses the
            # draft and its included copies ("Bad permissions", exit 255).
            from ..platform.windows.acl import drop_owner_rights

            drop_owner_rights(directory)
        query_args = dict(user=request.user, port=request.port)
        token = secrets.token_hex(6).upper()
        # Every file's option lines are tagged in the probed copy too, so
        # OpenSSH's answer names the lines it used (:mod:`.ssh_config_tags`).
        tagger: Optional[Tagger] = Tagger.for_texts(
            token,
            [snapshot.root_text, snapshot.target_text, snapshot.system_text,
             *snapshot.files.values()],
            commands,
        )
        probed_text, markers = _with_probes(tagger.tag(request.text, ""), token)

        # The draft of an included file: OpenSSH is asked about the root,
        # with the draft's copy in the file's place.
        target = context.target_path
        read_marker = ""
        if target is not None:
            # A marker above everything in the file: whether the root
            # reads it at all, for this host (an Include may stand under
            # a Host line).
            read_marker = f"SSHTUNE_PROBE_{token}_READ"
            markers[read_marker] = 0
            probed_text = f"SendEnv {read_marker}\n{probed_text}"
            plain = snapshot.write(os.path.join(directory, "plain"))
            probe_args = dict(target_text=probed_text, probe_token=token,
                              root_path=context.root_path)
            probed = snapshot.write(
                os.path.join(directory, "probed"), tagger=tagger, **probe_args,
            )
        else:
            plain = snapshot.write(os.path.join(directory, "plain"))
            probe_args = dict(root_text=probed_text, probe_token=token)
            probed = snapshot.write(
                os.path.join(directory, "probed"), tagger=tagger, **probe_args,
            )
        # The other files' blocks are marked too: which of them apply is
        # OpenSSH's answer as well, not sshtune's reading of their headers.
        file_markers = probed.probes
        asks_probe = bool(markers or file_markers or tagger.by_tag)
        draft_file, probe_file = plain.config, probed.config
        context_files = dict(plain.real_of)
        context_files.update(probed.real_of)
        answers_for = draft_file        # the file OpenSSH's complaints are about
        if target is not None:
            context_files[os.path.abspath(draft_file)] = context.root_path
            context_files[os.path.abspath(probe_file)] = context.root_path
            answers_for = plain.target_copy
            target_copy = plain.target_copy

        # The two questions about the draft do not depend on each other and
        # are asked at the same time, unless the configuration runs
        # commands: then one after the other, so that a command never runs
        # twice at once.
        probe_answer: List[tuple] = []
        probe_thread = None
        if asks_probe and commands:
            try:
                probe_answer.append(_query(probe_file, host, run, **query_args))
            except DraftEvaluationCancelled:
                raise
        elif asks_probe:

            def ask_probe() -> None:
                try:
                    probe_answer.append(_query(probe_file, host, run, **query_args))
                except DraftEvaluationCancelled:
                    pass

            probe_thread = threading.Thread(
                target=ask_probe, name="sshtune-draft-probe", daemon=True
            )
            probe_thread.start()
        try:
            values, pairs, stderr = _query(draft_file, host, run, **query_args)
        finally:
            if probe_thread is not None:
                probe_thread.join()
        if stderr:
            return SshConfigDraftEvaluation(
                errors=_errors(stderr, answers_for, context_files),
                **base,
            )
        run.check()
        if asks_probe and probe_answer and probe_answer[0][2] and tagger.by_tag:
            # A tag this OpenSSH refuses: ask again without tags, and let
            # the rules name the lines.
            untagged = _with_probes(request.text, token)[0]
            if target is not None:
                untagged = f"SendEnv {read_marker}\n{untagged}"
                probe_args["target_text"] = untagged
            else:
                probe_args["root_text"] = untagged
            probed = snapshot.write(os.path.join(directory, "probed-untagged"), **probe_args)
            file_markers = probed.probes
            tagger = None
            probe_answer = [_query(probed.config, host, run, **query_args)]
        if asks_probe and (not probe_answer or probe_answer[0][2]):
            # Without the second answer nothing says which blocks apply.
            # Reporting values with every block "skipped" would be a wrong
            # answer; no answer is the honest one.
            reason = probe_answer[0][2] if probe_answer else "ssh -G did not answer"
            return SshConfigDraftEvaluation(
                errors=(SshConfigDraftError("", 0, reason),),
                **base,
            )
        matched: Set[int] = set()
        read = target is None
        # Header lines of the other files' blocks that apply, by real file;
        # a file listed here with a line missing: that block does not apply.
        applied: Dict[str, Set[int]] = {}
        for real, _line in file_markers.values():
            applied.setdefault(os.path.abspath(real), set())
        if probe_answer:
            for entry in probe_answer[0][0].get("sendenv", ()):
                for name in entry.split():
                    if name == read_marker:
                        read = True
                    elif name in file_markers:
                        real, line = file_markers[name]
                        applied[os.path.abspath(real)].add(line)
                    elif name in markers:
                        matched.add(markers[name])

        defaults_values = _builtin_defaults(host, run)
        if target is None:
            lines, sources, includes, complete = _walk(
                request.text, host, matched, _effective_map(values), system, applied,
            )
        else:
            applied[os.path.abspath(target)] = set(matched) if read else set()
            lines, sources, includes, complete = _walk_included(
                request.text, host, matched if read else None,
                _effective_map(values), draft_file, target_copy, context_files, applied,
            )
        ignored = _ignored_lines(request.text)
        if ignored:
            lines = tuple(
                SshConfigDraftLine(line.line, SshConfigDraftLineState.IGNORED)
                if line.line in ignored else line
                for line in lines
            )
            sources = tuple(s for s in sources if s.file or s.line not in ignored)
        if tagger is not None and probe_answer:
            given = {k for k, v in (("user", request.user), ("port", request.port)) if v is not None}
            lines, sources = _with_tag_evidence(
                request.text, lines, sources, tagger, probe_answer[0][0], given,
            )

    # ssh -l / -p beat every line of the configuration: those values come
    # from the command line, and the lines that set them have no effect.
    command_line = tuple(key for key, given in (
        ("user", request.user), ("port", request.port),
    ) if given is not None)
    if command_line:
        lines, sources = _command_line_wins(request.text, lines, sources, command_line)
    defaults = tuple(sorted(
        key for key, entries in values.items()
        if key not in {source.key for source in sources}
        and key not in command_line
        and defaults_values.get(key) == entries
    ))
    return SshConfigDraftEvaluation(
        values=tuple(SshConfigDraftValue(key, value) for key, value in pairs),
        defaults=defaults,
        matched_blocks=tuple(sorted(matched)),
        lines=lines,
        sources=sources,
        includes=includes,
        sources_complete=complete,
        command_line=command_line,
        **base,
    )


def _command_line_wins(
    text: str,
    lines: Tuple[SshConfigDraftLine, ...],
    sources: Tuple[SshConfigDraftSource, ...],
    keys: Sequence[str],
) -> Tuple[Tuple[SshConfigDraftLine, ...], Tuple[SshConfigDraftSource, ...]]:
    """*lines* and *sources* once the command line sets *keys*: no line
    is their source, and a line that would have supplied one has no effect
    (decided by no line: ``decided_line`` 0)."""
    wanted = set(keys)
    keyword_at = {
        item.line: canonical_keyword(item.keyword)
        for block in scan_blocks(text) for item in block.lines
    }
    changed = tuple(
        SshConfigDraftLine(item.line, SshConfigDraftLineState.SHADOWED)
        if item.state is SshConfigDraftLineState.APPLIED
        and keyword_at.get(item.line) in wanted
        else item
        for item in lines
    )
    return changed, tuple(source for source in sources if source.key not in wanted)


_IGNORED_RE = re.compile(r'line 1: (?:Deprecated|Unsupported) option "')


def _ignored_lines(draft_text: str) -> Set[int]:
    """The draft's option lines of a keyword the installed ssh said it
    ignores (asked in :func:`_learn_aliases`), by line number."""
    from .keywords import ignored_by_openssh

    return {
        item.line
        for block in scan_blocks(draft_text) for item in block.lines
        if item.keyword.isalnum() and ignored_by_openssh(item.keyword)
    }


def _with_tag_evidence(
    draft_text: str,
    lines: Tuple[SshConfigDraftLine, ...],
    sources: Tuple[SshConfigDraftSource, ...],
    tagger: "Tagger",
    answer: Dict[str, List[str]],
    command_line: Set[str],
) -> Tuple[Tuple[SshConfigDraftLine, ...], Tuple[SshConfigDraftSource, ...]]:
    """The rules' lines and sources, corrected by the tagged answer: for an
    option whose lines were tagged, the lines OpenSSH used are the ones
    whose tags it printed, and no other tagged line was used."""
    used = tagger.used(answer)
    keyword_at = {
        item.line: canonical_keyword(item.keyword)
        for block in scan_blocks(draft_text) for item in block.lines
    }
    by_key = {source.key: source for source in sources}
    states = {line.line: line for line in lines}
    for key in tagger.tagged_keys:
        if key in command_line:
            continue                    # -l / -p: _command_line_wins decides
        taken = used.get(key, [])
        used_lines = {t.line for t in taken if t.file == ""}
        # A tagged line of a block that applies, not used: OpenSSH keeps one
        # line of this option, whatever the list of collected options says.
        passed_over = any(
            keyword_at.get(number) == key and tagger.is_tagged("", number)
            and number not in used_lines
            and state.state is not SshConfigDraftLineState.INACTIVE
            for number, state in states.items()
        )
        collects = len(taken) > 1 or (key in ACCUMULATING_DIRECTIVES and not passed_over)
        first = taken[0] if taken else None
        if first is not None and not collects:
            by_key[key] = SshConfigDraftSource(key, first.file, first.line, first.block)
        elif first is None and key not in tagger.untagged:
            by_key.pop(key, None)       # no line supplies it: a default
        winner = by_key.get(key)
        used_here = used_lines
        for number, state in list(states.items()):
            if keyword_at.get(number) != key:
                continue
            if number in used_here:         # even in a block thought not to apply
                states[number] = SshConfigDraftLine(
                    number, SshConfigDraftLineState.ACCUMULATED if collects
                    else SshConfigDraftLineState.APPLIED,
                )
                continue
            if state.state is SshConfigDraftLineState.INACTIVE:
                continue
            if tagger.is_tagged("", number) or (first is not None and not collects):
                if state.state is SshConfigDraftLineState.SHADOWED and first is None:
                    continue            # beaten by a line the tags cannot see
                decided = winner if winner is not None and not collects else None
                if decided is None and first is not None:
                    decided = SshConfigDraftSource(key, first.file, first.line, first.block)
                states[number] = SshConfigDraftLine(
                    number, SshConfigDraftLineState.SHADOWED,
                    decided_file=decided.file if decided else "",
                    decided_line=decided.line if decided else 0,
                    decided_block=decided.block if decided else "",
                )
    ordered = tuple(states[number] for number in sorted(states))
    return ordered, tuple(by_key.values())


def _walk_included(
    draft_text: str,
    host: str,
    matched: Optional[Set[int]],
    effective: Dict[str, object],
    root_copy: str,
    target_copy: str,
    real_of: Dict[str, str],
    applied: Optional[Dict[str, Set[int]]] = None,
) -> Tuple[
    Tuple[SshConfigDraftLine, ...],
    Tuple[SshConfigDraftSource, ...],
    Tuple[SshConfigDraftInclude, ...],
    bool,
]:
    """:func:`_walk` for the draft of an included file.

    What a line of such a file does depends on what OpenSSH read before
    reaching it, in other files. The line behind each option is therefore
    looked for across the whole configuration (the root copy, with the
    draft where the file stands), with the walk the rest of the app uses;
    a line of the draft is the one used when that walk names it. Which of
    the draft's blocks apply is OpenSSH's answer, as ever: *matched* is
    ``None`` when the root does not read the file for this host at all.
    """
    winners: Dict[str, SshConfigDraftSource] = {}
    own = os.path.abspath(target_copy)
    complete = True
    try:
        entries = earlier_directives(
            host, root_copy, effective, _whole=True, _applied=applied, _real_of=real_of,
        )
    except Exception:
        logger.warning("Sources of the configuration could not be worked out", exc_info=True)
        entries = []
        complete = False
    for entry in entries:
        setting = canonical_keyword(str(entry["key"]))
        if _winner(winners, setting) is not None:
            continue
        path = os.path.abspath(str(entry["file"]))
        winners[_slot(setting, str(entry["value"]))] = SshConfigDraftSource(
            key=setting,
            file="" if path == own else real_of.get(path, str(entry["file"])),
            line=int(entry["line"]),
            block=str(entry["block"]),
                inferred=True,
        )

    lines: List[SshConfigDraftLine] = []
    includes: List[SshConfigDraftInclude] = []
    include_base = str(openssh_user_dir())
    for block in scan_blocks(draft_text):
        applies = matched is not None and (block.kind == GLOBAL or block.line in matched)
        for item in block.lines:
            if not item.keyword.isalnum():
                continue
            if not applies:
                lines.append(SshConfigDraftLine(item.line, SshConfigDraftLineState.INACTIVE))
                continue
            if item.keyword == "include":
                files = tuple(_include_children(include_base, item.text))
                includes.append(SshConfigDraftInclude(item.line, files))
                lines.append(SshConfigDraftLine(item.line, SshConfigDraftLineState.INCLUDE))
                continue
            if item.keyword in ACCUMULATING_DIRECTIVES:
                lines.append(SshConfigDraftLine(item.line, SshConfigDraftLineState.ACCUMULATED))
                continue
            setting = canonical_keyword(item.keyword)
            winner = _winner(winners, setting)
            if winner is None or (not winner.file and winner.line == item.line):
                lines.append(SshConfigDraftLine(item.line, SshConfigDraftLineState.APPLIED))
            else:
                lines.append(SshConfigDraftLine(
                    item.line, SshConfigDraftLineState.SHADOWED,
                    decided_file=winner.file,
                    decided_line=winner.line,
                    decided_block=winner.block,
                ))
    return tuple(lines), tuple(winners.values()), tuple(includes), complete


def _walk(
    draft_text: str,
    host: str,
    matched: Set[int],
    effective: Dict[str, object],
    system: Optional[str],
    applied: Optional[Dict[str, Set[int]]] = None,
) -> Tuple[
    Tuple[SshConfigDraftLine, ...],
    Tuple[SshConfigDraftSource, ...],
    Tuple[SshConfigDraftInclude, ...],
    bool,
]:
    """Name the line behind each option, in the order OpenSSH reads.

    The blocks that apply are OpenSSH's answer (*matched*). Within them the
    first line of an option is the one used; a line inside a file an
    ``Include`` reads counts at the Include's place. Lines of files outside
    the draft are found with the walk the rest of the app uses for "an
    earlier block decides this".
    """
    # Keyed by slot: ProxyJump and ProxyCommand compete for one, so the
    # first of the two decides and the other is not used.
    winners: Dict[str, SshConfigDraftSource] = {}
    lines: List[SshConfigDraftLine] = []
    includes: List[SshConfigDraftInclude] = []
    include_base = str(openssh_user_dir())
    complete = [True]

    def take_file(path: str) -> None:
        try:
            entries = earlier_directives(host, path, effective, _whole=True, _applied=applied)
        except Exception:
            logger.warning("Sources in %s could not be worked out", path, exc_info=True)
            entries = []
            complete[0] = False
        for entry in entries:
            setting = canonical_keyword(str(entry["key"]))
            if _winner(winners, setting) is not None:
                continue
            winners[_slot(setting, str(entry["value"]))] = SshConfigDraftSource(
                key=setting,
                file=str(entry["file"]),
                line=int(entry["line"]),
                block=str(entry["block"]),
                inferred=True,
            )

    for block in scan_blocks(draft_text):
        applies = block.kind == GLOBAL or block.line in matched
        header = "" if block.kind == GLOBAL else (
            ("Host " if block.kind == "host" else "Match ") + block.patterns
        )
        for item in block.lines:
            if not item.keyword.isalnum():
                continue
            if not applies:
                lines.append(SshConfigDraftLine(item.line, SshConfigDraftLineState.INACTIVE))
                continue
            if item.keyword == "include":
                files = tuple(_include_children(include_base, item.text))
                includes.append(SshConfigDraftInclude(item.line, files))
                lines.append(SshConfigDraftLine(item.line, SshConfigDraftLineState.INCLUDE))
                for path in files:
                    take_file(path)
                continue
            if item.keyword in ACCUMULATING_DIRECTIVES:
                lines.append(SshConfigDraftLine(item.line, SshConfigDraftLineState.ACCUMULATED))
                continue
            setting = canonical_keyword(item.keyword)
            winner = _winner(winners, setting)
            if winner is None:
                winners[_slot(setting, item.value)] = SshConfigDraftSource(
                    setting, "", item.line, header,
                )
                lines.append(SshConfigDraftLine(item.line, SshConfigDraftLineState.APPLIED))
            else:
                lines.append(SshConfigDraftLine(
                    item.line, SshConfigDraftLineState.SHADOWED,
                    decided_file=winner.file,
                    decided_line=winner.line,
                    decided_block=winner.block,
                ))
    if system:
        take_file(system)
    return tuple(lines), tuple(winners.values()), tuple(includes), complete[0]


# -- the host's own lines in a rendered file ---------------------------------


def own_option_lines(text: str, host: str) -> Tuple[Tuple[int, str, str], ...]:
    """``(line, keyword, value)`` of every option line of *host*'s own
    ``Host`` blocks in *text*: the blocks whose ``Host`` line names it
    literally (a pattern that matches it is another block)."""
    from .ssh_config_document import split_host_tokens

    found: List[Tuple[int, str, str]] = []
    for block in scan_blocks(text):
        if block.kind != "host":
            continue
        try:
            tokens = split_host_tokens(block.patterns)
        except Exception:
            tokens = block.patterns.split()
        if host not in tokens:
            continue
        found.extend((item.line, item.keyword, item.value) for item in block.lines)
    return tuple(found)


def without_own_lines(text: str, host: str, keywords) -> str:
    """*text* with *host*'s own lines for *keywords* left out: what the host
    inherits for those keywords. Either spelling of a renamed keyword is
    one setting."""
    wanted = {canonical_keyword(keyword) for keyword in keywords}
    dropped = {
        line for line, keyword, _value in own_option_lines(text, host)
        if canonical_keyword(keyword) in wanted
    }
    if not dropped:
        return text
    return "".join(
        raw for number, raw in enumerate(
            split_config_lines(text, keepends=True), start=1
        )
        if number not in dropped
    )
