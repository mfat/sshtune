"""The host to check, as typed: ``[user@]host[:port]``.

What ``ssh`` would be given: the user as ``-l``, the port as ``-p``. An
IPv6 address takes a port only in brackets (``[2001:db8::1]:2200``); a bare
one (``2001:db8::1``) is all host. Anything that does not read as a port is
left in the host, for OpenSSH to judge.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class Target:
    host: str
    user: Optional[str] = None
    port: Optional[int] = None

    def ssh_args(self) -> list:
        """``-l user -p port host``, as ``ssh`` takes them."""
        args = []
        if self.user:
            args += ["-l", self.user]
        if self.port is not None:
            args += ["-p", str(self.port)]
        return args + [self.host]


def _port(text: str) -> Optional[int]:
    if not text.isdigit() or len(text) > 5:
        return None
    value = int(text)
    return value if 1 <= value <= 65535 else None


def parse_target(text: str) -> Target:
    text = (text or "").strip()
    user, separator, rest = text.rpartition("@")
    user = user if separator and user else None
    if not separator:
        rest = text
    host, port = rest, None
    if rest.startswith("["):
        close = rest.find("]")
        if close > 0:
            inside, after = rest[1:close], rest[close + 1:]
            if after.startswith(":") and _port(after[1:]) is not None:
                host, port = inside, _port(after[1:])
            elif not after:
                host = inside
    elif rest.count(":") == 1:
        name, _colon, tail = rest.partition(":")
        if name and _port(tail) is not None:
            host, port = name, _port(tail)
    return Target(host=host, user=user, port=port)
