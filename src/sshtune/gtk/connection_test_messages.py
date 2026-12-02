"""Wording for Quick Check and the Test Terminal (GTK-free).

The core reports outcome codes and what the log said
(:mod:`sshtune.core.trace`); everything a person reads is worded here.
"""
from __future__ import annotations

from gettext import gettext as _

from ..core import connection_test as ct
from ..core import trace as t
from ..core.store import display_name
from ..i18n import N_

_STAGE_TITLES = {
    t.RESOLVE: N_("Find host"),
    t.CONNECT: N_("Connect"),
    t.HOSTKEY: N_("Host key"),
    t.AUTH: N_("Log in"),
}


def stage_title(stage: str) -> str:
    return _(_STAGE_TITLES[stage])


def leg_title(leg: t.Leg, index: int, count: int) -> str:
    where = f"{leg.host}:{leg.port}" if leg.port else (leg.host or "?")
    if index < count - 1:
        return _("Jump host {where}").format(where=where)
    return _("Destination {where}").format(where=where)


def stage_detail(leg: t.Leg, stage: str) -> str:
    """What the log says about one stage of a leg."""
    state = leg.stages[stage]
    if state == t.NOT_REACHED:
        return _("Not reached")
    if stage == t.RESOLVE:
        return leg.address or leg.host
    if stage == t.CONNECT:
        if state == t.FAILED:
            return _("Failed")
        return _("Through a proxy") if leg.via_proxy and not leg.address else (
            leg.software or _("Connected"))
    if stage == t.HOSTKEY:
        text = f"{leg.hostkey_type} {leg.fingerprint}".strip()
        if leg.known_in[0]:
            text += "\n" + _("Known: {file}, line {line}").format(
                file=display_name(leg.known_in[0]), line=leg.known_in[1])
        return text or (_("Failed") if state == t.FAILED else "")
    if state == t.OK:
        key = leg.keys_accepted[-1] if leg.keys_accepted else ""
        if leg.method_used == "publickey" and key:
            return _("With key {key}").format(key=display_name(key))
        return _("With {method}").format(method=leg.method_used)
    left = ", ".join(leg.methods_left)
    return _("Methods left: {methods}").format(methods=left) if left else _("Failed")


def outcome_text(trace: t.Trace, *, quick: bool, finished: bool = True,
                 timed_out: bool = False) -> str:
    """One sentence: how the connection ended, or where it is."""
    if timed_out:
        return _("No answer within 30 seconds.")
    code = trace.outcome(finished=finished)
    leg = trace.destination
    where = f"{leg.host} port {leg.port}" if leg.port else leg.host
    terminal = _("Open the Test Terminal to type it.") if quick else ""
    if code == t.OUTCOME_RUNNING:
        return _("Connecting…")
    if code == t.OUTCOME_OK:
        return _("Connected and logged in.")
    if code == t.OUTCOME_RESOLVE_FAILED:
        return _("The host name {host} could not be found.").format(host=leg.host)
    if code == t.OUTCOME_CONNECT_REFUSED:
        return _("{where} refused the connection.").format(where=where)
    if code == t.OUTCOME_CONNECT_TIMEOUT:
        return _("{where} did not answer.").format(where=where)
    if code == t.OUTCOME_CONNECT_FAILED:
        reason = trace.failure.data.get("reason", "") if trace.failure else ""
        return _("Could not connect to {where}: {reason}").format(where=where, reason=reason)
    if code == t.OUTCOME_HOSTKEY_UNKNOWN:
        if quick:
            return _("The server's host key is not known yet, and ssh asks before "
                     "trusting a new one. Open the Test Terminal to see its fingerprint.")
        return _("The server's host key is not known, and ssh did not accept it.")
    if code == t.OUTCOME_HOSTKEY_CHANGED:
        file, line = leg.offending
        if file:
            return _("The server's host key has changed since it was saved "
                     "({file}, line {line}). ssh refuses to connect.").format(
                         file=display_name(file), line=line)
        return _("The server's host key has changed. ssh refuses to connect.")
    if code == t.OUTCOME_NEEDS_PASSPHRASE:
        key = display_name(leg.keys_accepted[-1]) if leg.keys_accepted else ""
        return " ".join(filter(None, [
            _("The server accepts the key {key}, but it needs its passphrase.").format(key=key),
            terminal,
        ]))
    if code == t.OUTCOME_KEY_PERMISSIONS:
        key = display_name(leg.keys_unprotected[-1]) if leg.keys_unprotected else ""
        return _("ssh ignored the key {key}: other users can read it. Make the "
                 "file readable only by you.").format(key=key)
    if code == t.OUTCOME_NEEDS_PASSWORD:
        return " ".join(filter(None, [
            _("Logging in needs a password or a one-time code."), terminal,
        ]))
    if code == t.OUTCOME_AUTH_DENIED:
        return _("The server refused every way of logging in that was tried ({methods}).").format(
            methods=", ".join(leg.methods_left))
    if trace.exit_status is not None:
        return _("ssh stopped (exit status {status}). See the log.").format(
            status=trace.exit_status)
    return _("ssh stopped. See the log.")


def pending_commands_text(commands) -> str:
    listing = "\n".join(commands)
    return _("This connection runs commands on this computer (ProxyCommand, "
             "KnownHostsCommand, LocalCommand or Match exec). Nothing runs until "
             "you allow them:\n{commands}").format(commands=listing)


def incomplete_text(reason: str) -> str:
    """Why the jump hosts could not all be checked (and nothing runs)."""
    if reason == ct.JUMP_CYCLE:
        return _("The jump hosts (ProxyJump) lead back to a host already on the way, "
                 "so ssh would never connect. Nothing was run.")
    if reason == ct.TOO_MANY_HOPS:
        return _("The connection goes through more than {count} jump hosts (ProxyJump), "
                 "too many to check what they would run. Nothing was run.").format(
                     count=ct.MAX_JUMP_HOSTS)
    return _("Not everything this connection would run could be checked. "
             "Nothing was run.")


def no_host_text() -> str:
    return _("Pick a Host block or type a host to test.")


def no_terminal_text() -> str:
    return _("The Test Terminal needs the gtkghostty terminal, which is not installed.")


def applied_text(file: str, line: int, pattern: str) -> str:
    return _("{file}, line {line}: {pattern}").format(
        file=display_name(file), line=line, pattern=pattern)
