"""``sshtune check`` and ``sshtune lint``, headless.

``check``: what OpenSSH resolves for a host.

Uses the same core as the window (no GTK is imported), the same trust in
the configuration's commands, and the same evaluation: the configuration
as ``ssh`` reads it, values from ``ssh -G``.

``lint``: what ssh would complain about in the configuration's files
(:mod:`sshtune.core.diagnostics`), and whether OpenSSH accepts it.

Exit status of ``check``: 0 evaluated; 1 the configuration could not be read or the
arguments are wrong; 2 OpenSSH rejects the configuration; 3 the
configuration runs commands that are not trusted (nothing was run).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from gettext import gettext as _
from typing import List, Optional

from . import i18n
from .backend import LocalBackend
from .core.store import display_name
from .errors import SshtuneError
from .models import EvaluateSshConfigDraftRequest
from .platform.paths import openssh_user_dir


def shell_argument(text: str, windows: Optional[bool] = None) -> str:
    """*text* quoted to paste as one argument: POSIX shell quoting, or on
    Windows the C runtime's (cmd and PowerShell keep backslashes in double
    quotes, so the JSON-style ``C:\\\\Users`` would allow another command)."""
    import shlex
    import subprocess

    if windows if windows is not None else sys.platform == "win32":
        return subprocess.list2cmdline([text])
    return shlex.quote(text)


EXIT_OK, EXIT_FAILED, EXIT_REJECTED, EXIT_UNTRUSTED = 0, 1, 2, 3


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sshtune check",
        description=_("Show what OpenSSH resolves for a host, and where each value comes from."),
    )
    parser.add_argument("host", help=_("host to resolve, as typed after ssh"))
    parser.add_argument(
        "-F", "--config", dest="config",
        help=_("configuration file (default: ~/.ssh/config)"),
    )
    parser.add_argument("-l", "--user", help=_("user, as ssh -l"))
    parser.add_argument("-p", "--port", type=int, help=_("port, as ssh -p"))
    parser.add_argument("--all", action="store_true", help=_("include OpenSSH defaults"))
    parser.add_argument("--json", action="store_true", help=_("print JSON"))
    parser.add_argument(
        "--allow-exec", action="append", default=[], metavar="COMMAND",
        help=_("run this Match exec command for this check only (repeatable)"),
    )
    parser.add_argument(
        "--trust", action="store_true",
        help=_("remember the commands given with --allow-exec for this configuration"),
    )
    return parser


def _where(source, root: str) -> str:
    file = display_name(source.file) if source.file else display_name(root)
    if source.block:
        return _("{file}, line {line} ({block})").format(
            file=file, line=source.line, block=source.block
        )
    return _("{file}, line {line}").format(file=file, line=source.line)


def main(argv: Optional[List[str]] = None) -> int:
    i18n.bind()
    args = _parser().parse_args(argv)
    root = os.path.abspath(os.path.expanduser(args.config or str(openssh_user_dir() / "config")))
    backend = LocalBackend(root)
    try:
        text = backend.get_ssh_config_text().text
    except SshtuneError as error:
        print(_("sshtune: {message}").format(message=error.message), file=sys.stderr)
        return EXIT_FAILED
    if args.trust and args.allow_exec:
        backend.trust_commands(args.allow_exec)
    try:
        request = EvaluateSshConfigDraftRequest(
            text=text, host=args.host, user=args.user, port=args.port,
            allowed_exec=tuple(args.allow_exec),
        )
    except (TypeError, ValueError) as error:
        print(_("sshtune: {message}").format(message=error), file=sys.stderr)
        return EXIT_FAILED
    evaluation = backend.evaluate_ssh_config_draft(request, execute=True)

    if args.json:
        print(json.dumps({
            "config": root,
            "host": args.host,
            "pending_exec": list(evaluation.pending_exec),
            "errors": [
                {"file": e.file or root, "line": e.line, "diagnostic": e.diagnostic}
                for e in evaluation.errors
            ],
            "values": [[v.key, v.value] for v in evaluation.values],
            "defaults": list(evaluation.defaults),
            "sources": {
                s.key: {"file": s.file or root, "line": s.line, "block": s.block,
                        "inferred": s.inferred}
                for s in evaluation.sources
            },
            "sources_complete": evaluation.sources_complete,
            "command_line": list(evaluation.command_line),
            "system_config": evaluation.system_config,
        }, indent=2))
    elif evaluation.pending_exec:
        print(_(
            "This configuration runs commands on this computer when OpenSSH "
            "reads it (Match exec). Nothing was run. To allow them:"
        ), file=sys.stderr)
        for command in evaluation.pending_exec:
            print(f"  --allow-exec {shell_argument(command)}", file=sys.stderr)
        print(_("Add --trust to remember them for this configuration."), file=sys.stderr)
    elif evaluation.errors:
        for error in evaluation.errors:
            place = display_name(error.file) if error.file else display_name(root)
            prefix = f"{place}:{error.line}" if error.line else place
            print(f"{prefix}: {error.diagnostic}", file=sys.stderr)
    else:
        sources = {s.key: s for s in evaluation.sources}
        defaults = set(evaluation.defaults)
        rows = []
        for value in evaluation.values:
            if value.key in defaults and not args.all:
                continue
            source = sources.get(value.key)
            if value.key in evaluation.command_line:
                origin = _("command line")
            elif source is not None:
                origin = _where(source, root)
                if source.inferred:
                    origin += " " + _("(inferred)")
            elif value.key in defaults:
                origin = _("OpenSSH default")
            else:
                origin = _("set by the configuration")
            rows.append((value.key, value.value, origin))
        width = max((len(key) for key, _v, _o in rows), default=0)
        value_width = min(max((len(v) for _k, v, _o in rows), default=0), 40)
        for key, value, origin in rows:
            print(f"{key:<{width}}  {value:<{value_width}}  {origin}")
        if not evaluation.sources_complete:
            print(_("Some sources could not be worked out."), file=sys.stderr)

    if evaluation.pending_exec:
        return EXIT_UNTRUSTED
    if evaluation.errors:
        return EXIT_REJECTED
    return EXIT_OK


def _lint_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sshtune lint",
        description=_("Report what ssh would complain about in a configuration."),
    )
    parser.add_argument(
        "-F", "--config", dest="config",
        help=_("configuration file (default: ~/.ssh/config)"),
    )
    parser.add_argument("--json", action="store_true", help=_("print JSON"))
    parser.add_argument("--strict", action="store_true",
                        help=_("fail on warnings too"))
    return parser


def lint_main(argv: Optional[List[str]] = None) -> int:
    """Exit status: 0 no errors (warnings allowed unless --strict); 1 the
    configuration could not be read; 2 errors found; 3 OpenSSH's own check
    was skipped because the configuration runs untrusted commands (the
    file checks still ran)."""
    from .core import diagnostics
    from .gtk import advanced_config_messages as messages

    i18n.bind()
    args = _lint_parser().parse_args(argv)
    root = os.path.abspath(os.path.expanduser(args.config or str(openssh_user_dir() / "config")))
    backend = LocalBackend(root)
    try:
        text = backend.get_ssh_config_text().text
        findings = list(backend.problems())
    except SshtuneError as error:
        print(_("sshtune: {message}").format(message=error.message), file=sys.stderr)
        return EXIT_FAILED
    # OpenSSH's own reading, with a host that names nothing: it rejects bad
    # lines whatever host is asked about.
    evaluation = backend.evaluate_ssh_config_draft(
        EvaluateSshConfigDraftRequest(text=text, host="sshtune-lint-check"), execute=True,
    )
    rejected = [
        {"file": e.file or root, "line": e.line, "diagnostic": e.diagnostic}
        for e in evaluation.errors
    ]
    errors = sum(f.severity == diagnostics.ERROR for f in findings) + len(rejected)
    warnings = sum(f.severity == diagnostics.WARNING for f in findings)
    if args.json:
        print(json.dumps({
            "config": root,
            "problems": [
                {"code": f.code, "severity": f.severity, "file": f.file, "line": f.line,
                 "subject": f.subject, "text": messages.finding_text(f)}
                for f in findings
            ],
            "rejected": rejected,
            "pending_exec": list(evaluation.pending_exec),
        }, indent=2))
    else:
        for item in rejected:
            place = display_name(item["file"])
            prefix = f"{place}:{item['line']}" if item["line"] else place
            print(f"{prefix}: {_('error')}: {item['diagnostic']}")
        for f in findings:
            place = display_name(f.file) + (f":{f.line}" if f.line else "")
            label = _("error") if f.severity == diagnostics.ERROR else _("warning")
            print(f"{place}: {label}: {messages.finding_text(f)}")
        if evaluation.pending_exec:
            print(_(
                "OpenSSH's own check was skipped: the configuration runs commands "
                "(Match exec) that are not trusted. Allow them with sshtune check "
                "--allow-exec ... --trust."
            ), file=sys.stderr)
        if not findings and not rejected and not evaluation.pending_exec:
            print(messages.no_problems_text())
    if errors or (args.strict and warnings):
        return EXIT_REJECTED
    if evaluation.pending_exec:
        return EXIT_UNTRUSTED
    return EXIT_OK
