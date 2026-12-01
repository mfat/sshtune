"""Testing a draft against a real server (GTK-free).

Both tests run the user's own ``ssh`` on a private copy of the draft, read
as a launch reads the saved file (``write_draft_for_launch``), passed with
``-F``. Nothing is written to the configuration.

* **Quick Check**: ``ssh -vv -o BatchMode=yes … exit`` with no terminal.
  ``ssh`` asks nothing, so a login that needs a password or a passphrase
  stops there, and says so (:mod:`sshtune.core.trace`). It checks a fresh
  connection: no multiplexing (``ControlPath=none``), no forwards
  (``ClearAllForwardings``), no ``LocalCommand``.
* **Test Terminal**: ``ssh -v`` in a terminal, where ``ssh`` asks what it
  needs itself. Its diagnostics go to a log the trace panel reads: through
  ``sh`` on POSIX, so the jump hosts' ``ssh`` logs there too (``-E`` only
  moves the first process's); through sshtune's relay on Windows.

Host keys are checked as the configuration says; sshtune adds nothing that
weakens that, and stores no secret. Commands the connection would run
(``ProxyCommand``, ``KnownHostsCommand``, ``LocalCommand`` and ``Match
exec``), jump hosts' included, run only once trusted.
"""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Tuple

from ..models import EvaluateSshConfigDraftRequest, SshConfigDraftEvaluation
from ..platform import flatpak
from ..platform.appimage_env import host_environment
from ..platform.process import hidden_console_kwargs
from .ssh_config_draft import write_draft_for_launch
from .target import Target, parse_target
from .trace import Trace

#: How long Quick Check waits for ssh, in seconds.
QUICK_CHECK_TIMEOUT = 30
_MAX_HOPS = 8
_SCRUBBED_ENV = ("SSH_ASKPASS", "SSH_ASKPASS_REQUIRE")


def _values(evaluation: SshConfigDraftEvaluation) -> Dict[str, str]:
    return {item.key: item.value for item in evaluation.values}


def _command_values(values: Dict[str, str], *, local: bool) -> List[str]:
    found = []
    for key in ("proxycommand", "knownhostscommand"):
        value = values.get(key, "")
        if value and value.lower() != "none":
            found.append(value)
    if local and values.get("permitlocalcommand", "no").lower() == "yes":
        value = values.get("localcommand", "")
        if value and value.lower() != "none":
            found.append(value)
    return found


def _hops(proxyjump: str) -> List[Target]:
    if not proxyjump or proxyjump.lower() == "none":
        return []
    hops = []
    for item in proxyjump.split(","):
        item = item.strip()
        if item.startswith("ssh://"):
            item = item[len("ssh://"):]
        if item:
            hops.append(parse_target(item))
    return hops


@dataclass
class Readiness:
    """Whether a test may run: the commands it would run that are not
    trusted (nothing runs until they are), or OpenSSH's own rejection."""

    pending: Tuple[str, ...] = ()
    errors: Tuple[str, ...] = ()
    evaluation: Optional[SshConfigDraftEvaluation] = None

    @property
    def ready(self) -> bool:
        return not self.pending and not self.errors


def readiness(backend, text: str, file: str, target: Target, *, local: bool) -> Readiness:
    """Ask OpenSSH about the destination and every jump host on its way,
    and collect what the connection would run. *local*: the test lets
    ``LocalCommand`` run (the Test Terminal; Quick Check turns it off)."""
    trusted = set(backend.trusted_commands())
    pending: List[str] = []
    seen = set()
    first: Optional[SshConfigDraftEvaluation] = None
    queue = [target]
    while queue and len(seen) <= _MAX_HOPS:
        hop = queue.pop(0)
        key = (hop.user, hop.host, hop.port)
        if key in seen:
            continue
        seen.add(key)
        evaluation = backend.evaluate_ssh_config_draft(EvaluateSshConfigDraftRequest(
            text=text, host=hop.host, user=hop.user, port=hop.port, file=file,
        ), channel="connection-test")
        first = first or evaluation
        if evaluation.pending_exec:
            return Readiness(pending=evaluation.pending_exec, evaluation=first)
        if evaluation.errors:
            return Readiness(
                errors=tuple(e.diagnostic for e in evaluation.errors), evaluation=first
            )
        values = _values(evaluation)
        for command in _command_values(values, local=local and hop is target):
            if command not in trusted and command not in pending:
                pending.append(command)
        queue.extend(_hops(values.get("proxyjump", "")))
    return Readiness(pending=tuple(pending), evaluation=first)


@dataclass
class Launch:
    """A private copy of the draft, ready for ``ssh -F``, removed with
    :meth:`cleanup`. ``real`` maps the copy's files to the ones they stand
    for, so trace lines name the user's files."""

    directory: str
    config: str
    real: Dict[str, str] = field(default_factory=dict)

    def real_path(self, path: str) -> str:
        return self.real.get(os.path.abspath(path), path)

    def name_real_files(self, line: str) -> str:
        """*line* of ssh's log with the copies' paths replaced by the files
        they stand for. Win32-OpenSSH logs paths with every backslash
        doubled: that spelling is replaced too, keeping it doubled."""
        for path, real in self.real.items():
            if "\\" in path:
                line = line.replace(path.replace("\\", "\\\\"), real.replace("\\", "\\\\"))
            line = line.replace(path, real)
        return line

    def cleanup(self) -> None:
        shutil.rmtree(self.directory, ignore_errors=True)


def prepare(backend, text: str, file: str, parent: Optional[str] = None) -> Optional[Launch]:
    """Write the draft where ``ssh`` can read it. None when the
    configuration does not read *file*. *parent*: where the private folder
    goes (default: in the Flatpak, one the host's ssh can see)."""
    directory = tempfile.mkdtemp(prefix="sshtune-test-", dir=parent or flatpak.launch_dir())
    if sys.platform == "win32":
        from ..platform.windows.acl import drop_owner_rights

        drop_owner_rights(directory)
    else:
        os.chmod(directory, 0o700)
    context = backend.context(file)
    config = write_draft_for_launch(text, context, directory)
    if config is None:
        shutil.rmtree(directory, ignore_errors=True)
        return None
    real = {os.path.abspath(config): str(context.target_path or context.root_path)}
    system = context.system_config
    if system:
        real[os.path.abspath(os.path.join(directory, "system_ssh_config"))] = system
    return Launch(directory, config, real)


def ssh_environment() -> Dict[str, str]:
    """The environment ssh runs in: the user's, without an askpass
    helper, so ssh asks in the terminal (or, in BatchMode, not at all)."""
    env = host_environment()           # not the AppImage's own paths
    for name in _SCRUBBED_ENV:
        env.pop(name, None)
    return env


def quick_check_argv(launch: Launch, target: Target, ssh: str = "ssh") -> List[str]:
    return flatpak.host_command([
        ssh, "-F", launch.config, "-vv", "-T",
        "-o", "BatchMode=yes",
        "-o", f"ConnectTimeout={min(QUICK_CHECK_TIMEOUT, 15)}",
        "-o", "ControlPath=none",
        "-o", "ClearAllForwardings=yes",
        "-o", "PermitLocalCommand=no",
        *target.ssh_args(), "exit",
    ])


def terminal_ssh_argv(launch: Launch, target: Target, ssh: str = "ssh") -> List[str]:
    """The Test Terminal's ssh itself (where something else sends its
    stderr to the log: the Flatpak's host helper)."""
    return [ssh, "-F", launch.config, "-v", *target.ssh_args()]


def terminal_argv(launch: Launch, target: Target, log: str, ssh: str = "ssh") -> List[str]:
    """The Test Terminal's command. POSIX: ssh's diagnostics, its jump
    hosts' included, go to *log* through sh (arguments passed as positional
    parameters: nothing is quoted into a shell line). Windows: through
    sshtune's own relay (platform/ssh_log_relay.py), as ``-E`` keeps the log
    unreadable until ssh exits there."""
    ssh_args = [ssh, "-F", launch.config, "-v", *target.ssh_args()]
    if os.name == "nt":
        from ..platform.ssh_log_relay import relay_argv

        return relay_argv(log, ssh_args)
    return ["/bin/sh", "-c", 'log=$1; shift; exec "$@" 2>>"$log"', "sshtune-test", log,
            *ssh_args]


@dataclass
class QuickCheckResult:
    trace: Trace
    exit_status: Optional[int]
    timed_out: bool = False
    cancelled: bool = False

    @property
    def outcome(self) -> str:
        return self.trace.outcome(finished=True)


def run_quick_check(
    launch: Launch, target: Target, cancelled: Optional[Callable[[], bool]] = None,
    on_line: Optional[Callable[[str], None]] = None, ssh: str = "ssh",
) -> QuickCheckResult:
    """Run Quick Check and read what ssh said, line by line (*on_line* is
    called from this thread)."""
    argv = quick_check_argv(launch, target, ssh)
    kwargs = hidden_console_kwargs()
    if os.name != "nt":
        kwargs["start_new_session"] = True
    process = subprocess.Popen(
        argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE, text=True, errors="replace", env=ssh_environment(),
        **kwargs,
    )
    trace = Trace()
    stopped = {"timeout": False, "cancel": False}

    def watchdog() -> None:
        waited = 0.0
        while process.poll() is None:
            if cancelled is not None and cancelled():
                stopped["cancel"] = True
                break
            if waited >= QUICK_CHECK_TIMEOUT:
                stopped["timeout"] = True
                break
            threading.Event().wait(0.1)
            waited += 0.1
        if process.poll() is None:
            _stop(process)

    guard = threading.Thread(target=watchdog, daemon=True, name="sshtune-quick-check")
    guard.start()
    assert process.stderr is not None
    for line in process.stderr:
        line = launch.name_real_files(line.rstrip("\n"))
        trace.feed(line)
        if on_line is not None:
            on_line(line)
    status = process.wait()
    guard.join(timeout=2)
    trace.exit_status = status
    return QuickCheckResult(trace, status, stopped["timeout"], stopped["cancel"])


def _stop(process: "subprocess.Popen") -> None:
    try:
        if os.name != "nt":
            os.killpg(process.pid, signal.SIGTERM)
        else:
            process.terminate()
    except (OSError, ProcessLookupError):
        pass
    try:
        process.wait(timeout=3)
    except subprocess.TimeoutExpired:
        try:
            if os.name != "nt":
                os.killpg(process.pid, signal.SIGKILL)
            else:
                process.kill()
        except (OSError, ProcessLookupError):
            pass


__all__ = [
    "Launch", "QuickCheckResult", "Readiness", "prepare", "quick_check_argv",
    "readiness", "run_quick_check", "ssh_environment", "terminal_argv",
]
