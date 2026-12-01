"""What a connection did, read from ``ssh -v`` output (GTK-free).

Fed line by line (a live log works too). The log is cut into *legs*: each
jump host in turn, then the destination. Every ``ssh`` process prints
``Authenticating to HOST:PORT as 'USER'`` once, after it reached its server
and before the key exchange; the jump hop's process finishes before the
next leg starts talking, so lines fall in order even though the processes
share one log. Lines before a leg's ``Authenticating`` line (resolving,
connecting) belong to the leg that is about to start.

Checked against OpenSSH 8.9, 9.2, 10.2 and 10.6 client logs
(``tests/fixtures/trace``); a line not understood is kept as it is.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

# Stages of one leg, in order.
RESOLVE, CONNECT, HOSTKEY, AUTH = "resolve", "connect", "hostkey", "auth"
STAGES = (RESOLVE, CONNECT, HOSTKEY, AUTH)

# Stage states.
NOT_REACHED, OK, FAILED = "not_reached", "ok", "failed"

# Outcomes of the whole connection (the reason it stopped, or OK).
OUTCOME_OK = "ok"
OUTCOME_RUNNING = "running"
OUTCOME_RESOLVE_FAILED = "resolve_failed"
OUTCOME_CONNECT_REFUSED = "connect_refused"
OUTCOME_CONNECT_TIMEOUT = "connect_timeout"
OUTCOME_CONNECT_FAILED = "connect_failed"
OUTCOME_HOSTKEY_UNKNOWN = "hostkey_unknown"
OUTCOME_HOSTKEY_CHANGED = "hostkey_changed"
OUTCOME_NEEDS_PASSPHRASE = "needs_passphrase"
OUTCOME_KEY_PERMISSIONS = "key_permissions"     # ssh ignored a key others can read
OUTCOME_NEEDS_PASSWORD = "needs_password"
OUTCOME_AUTH_DENIED = "auth_denied"
OUTCOME_UNKNOWN_FAILURE = "unknown_failure"

_DEBUG = re.compile(r"^debug[123]: (.*)$")
_PATTERNS = [
    ("banner", re.compile(r"^OpenSSH_\S+")),
    ("config_read", re.compile(r"^Reading configuration data (?P<file>.+)$")),
    ("config_applied", re.compile(
        r"^(?P<file>.+) line (?P<line>\d+): Applying options for (?P<pattern>.+)$")),
    ("proxy", re.compile(r"^Executing proxy command: (?P<command>.+)$")),
    ("proxy_jump", re.compile(r"^Setting implicit ProxyCommand from ProxyJump: (?P<command>.+)$")),
    ("connecting", re.compile(
        r"^Connecting to (?P<host>\S+) \[(?P<address>[^\]]*)\] port (?P<port>\d+)\.$")),
    ("connected", re.compile(r"^Connection established\.$")),
    ("remote", re.compile(
        r"^Remote protocol version [\d.]+, remote software version (?P<software>.+)$")),
    ("authenticating", re.compile(
        r"^Authenticating to (?P<host>.+):(?P<port>\d+) as '(?P<user>.*)'$")),
    ("hostkey", re.compile(r"^Server host key: (?P<type>\S+) (?P<fingerprint>\S+)$")),
    ("hostkey_known", re.compile(r"^Host '(?P<host>.+)' is known and matches the (?P<type>\S+) host key\.$")),
    ("hostkey_found", re.compile(r"^Found key in (?P<file>.+):(?P<line>\d+)$")),
    ("methods", re.compile(r"^Authentications that can continue: (?P<methods>.+)$")),
    ("method", re.compile(r"^Next authentication method: (?P<method>\S+)$")),
    ("key_offered", re.compile(r"^Offering public key: (?P<key>\S+)")),
    ("key_accepted", re.compile(r"^Server accepts key: (?P<key>\S+)")),
    ("no_more_methods", re.compile(r"^No more authentication methods to try\.$")),
]
_PLAIN = [
    # Before OpenSSH 10 the version line has no "debug1: " in front.
    ("banner", re.compile(r"^OpenSSH_(?:for_Windows_)?\d[^,]*, ")),
    ("key_unprotected", re.compile(r'^Load key "(?P<key>.+)": bad permissions$')),
    # Win32-OpenSSH reports a refused connection here, after "Connection
    # established." (host UNKNOWN, port -1).
    ("banner_failed", re.compile(
        r"^banner exchange: Connection to (?P<host>\S+) port (?P<port>-?\d+): (?P<reason>.+)$")),
    ("resolve_failed", re.compile(r"^ssh: Could not resolve hostname (?P<host>\S+): (?P<reason>.+)$")),
    ("connect_failed", re.compile(
        r"^ssh: connect to host (?P<host>\S+) port (?P<port>\d+): (?P<reason>.+)$")),
    ("authenticated", re.compile(
        r"^Authenticated to (?P<host>\S+) \((?P<via>[^)]*)\) using \"(?P<method>[^\"]+)\"\.$")),
    ("denied", re.compile(r"^(?P<who>\S+): Permission denied \((?P<methods>[^)]*)\)\.$")),
    ("hostkey_changed", re.compile(r"^@\s+WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!")),
    ("hostkey_offending", re.compile(r"^Offending \S+ key in (?P<file>.+):(?P<line>\d+)$")),
    ("hostkey_failed", re.compile(r"^Host key verification failed\.$")),
    ("timeout", re.compile(r"^(?:ssh: )?connect to host .* port \d+: Connection timed out$")),
]


@dataclass
class TraceEvent:
    kind: str
    line: int                       # 1-based line of the log
    text: str                       # the line as ssh wrote it
    data: Dict[str, str] = field(default_factory=dict)


@dataclass
class Leg:
    """One ssh process's way to its server: a jump host, or the destination."""

    host: str = ""
    port: str = ""
    user: str = ""
    address: str = ""
    via_proxy: bool = False
    software: str = ""
    hostkey_type: str = ""
    fingerprint: str = ""
    known_in: Tuple[str, int] = ("", 0)
    offending: Tuple[str, int] = ("", 0)
    keys_offered: List[str] = field(default_factory=list)
    keys_accepted: List[str] = field(default_factory=list)
    #: Keys ssh would not load: readable by others ("bad permissions").
    keys_unprotected: List[str] = field(default_factory=list)
    methods_left: List[str] = field(default_factory=list)
    method_used: str = ""
    stages: Dict[str, str] = field(default_factory=lambda: {s: NOT_REACHED for s in STAGES})
    hostkey_changed: bool = False


class Trace:
    def __init__(self) -> None:
        self.events: List[TraceEvent] = []
        self.legs: List[Leg] = []
        self._next = Leg()              # the leg about to start
        self._started = False           # its Authenticating line was seen
        self.config_applied: List[Tuple[str, int, str]] = []
        self.proxies: List[str] = []
        #: ssh processes that wrote to this log (each prints its version
        #: first), and how many of them have logged in: with jump hosts the
        #: connection is up only when every one has.
        self.processes = 0
        self.logins = 0
        self.messages: List[str] = []   # lines ssh wrote for people, not debug
        self.failure: Optional[TraceEvent] = None
        self.exit_status: Optional[int] = None
        #: Win32-OpenSSH (from its version line) doubles every backslash in
        #: the paths it logs; they are given back as written.
        self.win32 = False

    # -- reading -------------------------------------------------------------

    def feed_text(self, text: str) -> None:
        for line in text.splitlines():
            self.feed(line)

    def feed(self, raw: str) -> TraceEvent:
        number = len(self.events) + 1
        text = raw.rstrip("\r\n")
        debug = _DEBUG.match(text)
        body = debug.group(1) if debug else text
        event = TraceEvent("other", number, text)
        for kind, pattern in (_PATTERNS if debug else _PLAIN):
            match = pattern.match(body)
            if match:
                data = match.groupdict()
                if self.win32:
                    for name in ("file", "key"):
                        if data.get(name):
                            data[name] = data[name].replace("\\\\", "\\")
                event = TraceEvent(kind, number, text, data)
                break
        if not debug and event.kind == "other" and text.strip():
            event.kind = "message"
        self.events.append(event)
        self._apply(event)
        return event

    @property
    def current(self) -> Leg:
        """The leg the latest lines are about."""
        return self.legs[-1] if self._started and self.legs else self._next

    def _begin_leg(self, data: Dict[str, str]) -> None:
        leg = self._next
        leg.host = leg.host or data.get("host", "")
        leg.port = data.get("port", leg.port)
        leg.user = data.get("user", "")
        # Reached its server: whatever it did to get there worked.
        for stage in (RESOLVE, CONNECT):
            leg.stages[stage] = OK
        self.legs.append(leg)
        self._next = Leg()
        self._started = True

    def _apply(self, event: TraceEvent) -> None:
        data, kind = event.data, event.kind
        upcoming = self._next
        if kind == "banner":
            self.processes += 1
            self.win32 = self.win32 or "for_Windows" in event.text
        elif kind == "config_applied":
            self.config_applied.append((data["file"], int(data["line"]), data["pattern"]))
        elif kind in ("proxy", "proxy_jump"):
            # Said by the process that will talk through it, before the
            # proxy's own legs: the leg it is about is marked by its
            # "Authenticated to ... (via proxy)" line.
            self.proxies.append(data["command"])
        elif kind == "connecting":
            upcoming.host, upcoming.address, upcoming.port = (
                data["host"], data["address"], data["port"])
            upcoming.stages[RESOLVE] = OK
        elif kind == "connected":
            upcoming.stages[CONNECT] = OK
        elif kind == "remote":
            upcoming.software = data["software"]
        elif kind == "authenticating":
            self._begin_leg(data)
        elif kind == "hostkey":
            self.current.hostkey_type, self.current.fingerprint = data["type"], data["fingerprint"]
        elif kind == "hostkey_known":
            self.current.stages[HOSTKEY] = OK
        elif kind == "hostkey_found":
            self.current.known_in = (data["file"], int(data["line"]))
        elif kind == "methods":
            self.current.stages[HOSTKEY] = OK       # past the key exchange
            self.current.methods_left = data["methods"].split(",")
        elif kind == "key_offered":
            self.current.keys_offered.append(data["key"])
        elif kind == "key_accepted":
            self.current.keys_accepted.append(data["key"])
        elif kind == "key_unprotected":
            self.current.keys_unprotected.append(data["key"])
        elif kind == "authenticated":
            self.logins += 1
            leg = self.current
            leg.method_used = data["method"]
            leg.stages[AUTH] = OK
            leg.stages[HOSTKEY] = OK
            if data.get("via") == "via proxy":
                leg.via_proxy = True
        elif kind == "resolve_failed":
            upcoming.host = upcoming.host or data["host"]
            upcoming.stages[RESOLVE] = FAILED
            self._fail(event)
        elif kind in ("connect_failed", "banner_failed"):
            if data["host"] != "UNKNOWN":
                upcoming.host = upcoming.host or data["host"]
            if data["port"] != "-1":
                upcoming.port = data["port"]
            upcoming.stages[RESOLVE] = OK
            upcoming.stages[CONNECT] = FAILED
            self._fail(event)
        elif kind == "hostkey_changed":
            self.current.hostkey_changed = True
        elif kind == "hostkey_offending":
            self.current.offending = (data["file"], int(data["line"]))
        elif kind == "hostkey_failed":
            self.current.stages[HOSTKEY] = FAILED
            self._fail(event)
        elif kind == "denied":
            self.current.methods_left = data["methods"].split(",")
            self.current.stages[AUTH] = FAILED
            self._fail(event)
        elif kind == "message":
            self.messages.append(event.text)

    def _fail(self, event: TraceEvent) -> None:
        if self.failure is None:
            self.failure = event

    # -- what it comes to -------------------------------------------------------

    def shown_legs(self) -> List[Leg]:
        """The legs to show: those that reached their server, and the one
        on its way (or stopped on its way) to the next."""
        legs = list(self.legs)
        upcoming = self._next
        if upcoming.stages[RESOLVE] != NOT_REACHED or upcoming.stages[CONNECT] != NOT_REACHED:
            legs.append(upcoming)
        return legs

    @property
    def destination(self) -> Leg:
        """The leg that failed or the last one: the destination unless a
        jump host stopped the way."""
        if self.failure is not None and not self._started:
            return self._next
        if self.failure is not None and self.failure.kind in ("resolve_failed", "connect_failed", "banner_failed"):
            return self._next if self._next.stages[RESOLVE] == FAILED or \
                self._next.stages[CONNECT] == FAILED else self.current
        return self.current

    def outcome(self, finished: bool = True) -> str:
        """Why the connection stopped (or ``ok``). *finished*: ssh exited;
        otherwise a connection that has not failed is still ``running``."""
        failure = self.failure
        if failure is None:
            # Every ssh process logged in: a jump host's login alone is not
            # the destination's (the destination's process logs in last).
            if self.legs and self.legs[-1].stages[AUTH] == OK and self.logins >= self.processes:
                return OUTCOME_OK
            return OUTCOME_UNKNOWN_FAILURE if finished else OUTCOME_RUNNING
        if failure.kind == "resolve_failed":
            return OUTCOME_RESOLVE_FAILED
        if failure.kind in ("connect_failed", "banner_failed"):
            reason = failure.data.get("reason", "").lower()
            if "refused" in reason:
                return OUTCOME_CONNECT_REFUSED
            if "timed out" in reason:
                return OUTCOME_CONNECT_TIMEOUT
            return OUTCOME_CONNECT_FAILED
        leg = self.destination
        if failure.kind == "hostkey_failed":
            return OUTCOME_HOSTKEY_CHANGED if leg.hostkey_changed else OUTCOME_HOSTKEY_UNKNOWN
        if failure.kind == "denied":
            # The server took a key, and still no login: the key could not
            # be used without a prompt (a passphrase), as in BatchMode --
            # unless ssh refused to load it for its permissions.
            if [key for key in leg.keys_accepted if key not in leg.keys_unprotected]:
                return OUTCOME_NEEDS_PASSPHRASE
            if leg.keys_unprotected:
                return OUTCOME_KEY_PERMISSIONS
            if {"password", "keyboard-interactive"} & set(leg.methods_left):
                return OUTCOME_NEEDS_PASSWORD
            return OUTCOME_AUTH_DENIED
        return OUTCOME_UNKNOWN_FAILURE


def parse(text: str) -> Trace:
    trace = Trace()
    trace.feed_text(text)
    return trace
