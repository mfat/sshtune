"""Which line each value comes from, as OpenSSH answers it.

``ssh -G`` prints the values it settles on, not the lines they come from,
and the same value may stand on several lines (or be OpenSSH's default).
So the copy OpenSSH reads for the evaluation's second question (the one
whose markers say which blocks apply) also gives every line of an option
listed here a value of its own, a *tag*: the first ``Port`` line becomes
``Port 40001``, the second ``Port 40002``, an ``IdentityFile`` line
``/sshtune-tag-<token>/3``. The tags ``ssh -G`` prints name the lines it
used, in its order; a tagged line whose tag is missing was not used. No
rule of which line wins (first one, every one, ProxyJump against
ProxyCommand) is involved.

A line keeps its own value, and the rules decide for it, when a tag would
change the question:

* the option is not listed here: yes/no and other choices have too few
  values to tell lines apart; ``Hostname``, ``User`` and ``Tag`` decide
  which blocks apply;
* its value is ``none``, which means something else than any value
  (``ProxyJump none`` does not stop a later ``ProxyCommand``);
* ``SendEnv`` when any line removes a pattern (``SendEnv -LC_*``): a tag
  would escape the removal;
* ``Port``, ``ProxyJump`` and ``HostKeyAlias`` when a ``Match exec``
  command uses a ``%`` token, which may expand them.

OpenSSH lists an identity file, a certificate file or a forward only once,
however many lines name it; their tagged lines no longer name the same
thing, so of the tagged lines it used, one repeating an earlier one's
value is dropped, as OpenSSH dropped it.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .keywords import canonical_keyword
from .ssh_config_document import _openssh_argv_split, split_config_lines

#: How each option is tagged.
_KINDS = {
    "port": "port",
    "localforward": "forward",
    "remoteforward": "forward",
    "dynamicforward": "port",
    "serveraliveinterval": "number",
    "serveralivecountmax": "number",
    "connecttimeout": "number",
    "connectionattempts": "number",
    "identityfile": "path",
    "certificatefile": "path",
    "userknownhostsfile": "path",
    "globalknownhostsfile": "path",
    "controlpath": "path",
    "identityagent": "path",
    "revokedhostkeys": "path",
    "xauthlocation": "path",
    "pkcs11provider": "path",
    "securitykeyprovider": "path",
    "proxyjump": "word",
    "proxycommand": "word",
    "localcommand": "word",
    "hostkeyalias": "word",
    "bindaddress": "word",
    "setenv": "setenv",
    "sendenv": "env",
    "permitremoteopen": "open",
    # OpenSSH takes the last line of this one, in any block, applying or not.
    "streamlocalbindmask": "mask",
    # Read from every block, applying or not; one of few values each.
    "syslogfacility": "choice",
}
#: The values a "choice" option's lines take, one per line, while they last.
_CHOICES = {
    "syslogfacility": ["DAEMON", "USER", "AUTH", "LOCAL0", "LOCAL1", "LOCAL2", "LOCAL3",
                       "LOCAL4", "LOCAL5", "LOCAL6", "LOCAL7"],
}
_FIRST_CHOICE = 6000000
_FIRST_MASK = 5000000
#: Options OpenSSH lists a value of once, however many lines give it
#: (readconf.c: add_identity_file, add_certificate_file, add_*_forward).
_UNIQUE = frozenset({"identityfile", "certificatefile", "localforward", "remoteforward",
                     "dynamicforward"})
#: Options a ``Match exec`` command's ``%`` tokens may expand (%p, %j, %C, %k).
_IN_EXEC_TOKENS = frozenset({"port", "proxyjump", "hostkeyalias"})
_FIRST_PORT = 40000
_LAST_PORT = 65000
_FIRST_NUMBER = 7000000

_OPTION_RE = re.compile(
    r'^(?P<indent>[ \t]*)(?P<q>"?)(?P<keyword>[A-Za-z][A-Za-z0-9]*)(?P=q)(?P<sep>[ \t]*=[ \t]*|[ \t]+)'
    r"(?P<value>\S.*?)[ \t]*(?P<end>\r?\n)?$",
    re.DOTALL,
)
_HEADER_RE = re.compile(r"^[ \t]*(host|match)(?:[ \t]*=[ \t]*|[ \t]+)(.*?)[ \t]*\r?\n?$",
                        re.IGNORECASE | re.DOTALL)


@dataclass(frozen=True)
class TaggedLine:
    key: str
    file: str           # "" for the draft
    line: int
    block: str
    #: The line's own arguments, as OpenSSH splits them.
    args: Tuple[str, ...] = field(default=(), compare=False)


def _args(value: str) -> Tuple[str, ...]:
    try:
        return tuple(_openssh_argv_split(value, comments=True))
    except ValueError:
        return tuple(value.split())


@dataclass
class Tagger:
    """Tags the lines of every file of one evaluation (see the module)."""

    token: str
    commands: Sequence[str] = ()
    #: Whether some line of the configuration removes a SendEnv pattern.
    sendenv_removal: bool = False
    by_tag: Dict[int, TaggedLine] = field(default_factory=dict)
    #: Options with a line that kept its own value.
    untagged: Set[str] = field(default_factory=set)
    _ports: int = _FIRST_PORT
    _count: int = 0
    _masks: int = 0
    _choices: Dict[str, int] = field(default_factory=dict)

    @classmethod
    def for_texts(cls, token: str, texts: Iterable[str], commands: Sequence[str]) -> "Tagger":
        removal = False
        for text in texts:
            for raw in split_config_lines(text or "", keepends=True):
                match = _OPTION_RE.match(raw)
                if match and canonical_keyword(match["keyword"]) == "sendenv" and any(
                    word.startswith("-") for word in _args(match["value"])
                ):
                    removal = True
        return cls(token.lower(), tuple(commands), removal)

    @property
    def tagged_keys(self) -> Set[str]:
        return {tagged.key for tagged in self.by_tag.values()}

    def _taggable(self, key: str, value: str) -> bool:
        if key not in _KINDS or value.strip().strip('"').lower() == "none":
            return False
        if key == "sendenv" and self.sendenv_removal:
            return False
        if key in _IN_EXEC_TOKENS and any("%" in command for command in self.commands):
            return False
        return True

    def _tag(self, key: str) -> Optional[Tuple[int, str]]:
        kind = _KINDS[key]
        if kind == "mask":
            if self._masks > 0o777:
                return None
            self._masks += 1
            return _FIRST_MASK + self._masks - 1, f"0{self._masks - 1:o}"
        if kind == "choice":
            index = self._choices.get(key, 0)
            if index >= len(_CHOICES[key]):
                return None
            self._choices[key] = index + 1
            return _FIRST_CHOICE + index, _CHOICES[key][index]
        if kind in ("port", "forward"):
            if self._ports > _LAST_PORT:
                return None
            number = self._ports
            self._ports += 1
            return number, (f"{number} localhost:{number}" if kind == "forward" else str(number))
        if self._count >= _FIRST_PORT - 1:
            return None                 # ids of words would meet the ports'
        self._count += 1
        number = self._count
        if kind == "number":
            return _FIRST_NUMBER + number, str(_FIRST_NUMBER + number)
        if kind == "path":
            return number, f"/sshtune-tag-{self.token}/{number}"
        if kind == "word":
            return number, f"sshtune-tag-{self.token}-{number}"
        if kind == "open":
            return number, f"sshtune-tag-{self.token}-{number}:1"
        name = f"SSHTUNE_TAG_{self.token.upper()}_{number}"
        return number, (name + "=1" if kind == "setenv" else name)

    def tag(self, text: str, file: str) -> str:
        """*text* (of *file*, "" for the draft) with its lines tagged; line
        numbers are kept."""
        out: List[str] = []
        block = ""
        for number, raw in enumerate(split_config_lines(text, keepends=True), start=1):
            header = _HEADER_RE.match(raw)
            if header:
                block = ("Host " if header[1].lower() == "host" else "Match ") + header[2]
                out.append(raw)
                continue
            match = _OPTION_RE.match(raw)
            key = canonical_keyword(match["keyword"]) if match else ""
            if not match or key not in _KINDS:
                out.append(raw)
                continue
            made = self._tag(key) if self._taggable(key, match["value"]) else None
            if made is None:
                self.untagged.add(key)
                out.append(raw)
                continue
            tag_id, value = made
            self.by_tag[tag_id] = TaggedLine(key, file, number, block, _args(match["value"]))
            out.append(
                f"{match['indent']}{match['q']}{match['keyword']}{match['q']}"
                f"{match['sep']}{value}{match['end'] or ''}"
            )
        return "".join(out)

    def is_tagged(self, file: str, line: int) -> bool:
        return any(t.file == file and t.line == line for t in self.by_tag.values())

    def used(self, values: Dict[str, List[str]]) -> Dict[str, List[TaggedLine]]:
        """The tagged lines OpenSSH used, by option, in its order, from its
        answer to the tagged copy (*values*: key -> values as printed)."""
        word = re.compile(rf"sshtune-tag-{re.escape(self.token)}[-/](\d+)", re.IGNORECASE)
        env = re.compile(rf"SSHTUNE_TAG_{re.escape(self.token.upper())}" r"[_]([0-9]+)")
        found: Dict[str, List[TaggedLine]] = {}
        seen: Dict[str, Set[Tuple[str, ...]]] = {}
        for key in self.tagged_keys:
            kind = _KINDS[key]
            for value in values.get(key, ()):
                ids: List[int] = []
                if kind in ("port", "forward", "number"):
                    first = re.match(r"\d+", value.strip())
                    ids = [int(first.group())] if first else []
                elif kind == "mask":
                    ids = [_FIRST_MASK + int(value.strip(), 8)] if value.strip().isdigit() else []
                elif kind == "choice":
                    upper = value.strip().upper()
                    ids = [_FIRST_CHOICE + i for i, c in enumerate(_CHOICES[key]) if c == upper]
                elif kind in ("setenv", "env"):
                    ids = [int(n) for n in env.findall(value)]
                else:
                    ids = [int(n) for n in word.findall(value)]
                for tag_id in ids:
                    tagged = self.by_tag.get(tag_id)
                    if tagged is None or tagged.key != key:
                        continue
                    if key in _UNIQUE:
                        if tagged.args in seen.setdefault(key, set()):
                            continue    # a repeat OpenSSH did not list
                        seen[key].add(tagged.args)
                    found.setdefault(key, []).append(tagged)
        return found
