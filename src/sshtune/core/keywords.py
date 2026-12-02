"""Keyword spellings OpenSSH treats as one setting.

Copied from SSH Pilot (core/connections/auth_preferences.py); see NOTICE.
"""
from __future__ import annotations

PUBKEY_KEYWORD = "pubkeyauthentication"
KBDINTERACTIVE_KEYWORD = "kbdinteractiveauthentication"
AUTH_KEYWORD_ALIASES = {
    "challengeresponseauthentication": KBDINTERACTIVE_KEYWORD,
    "skeyauthentication": KBDINTERACTIVE_KEYWORD,
    "tisauthentication": KBDINTERACTIVE_KEYWORD,
    "dsaauthentication": PUBKEY_KEYWORD,
}
#: Every other old spelling OpenSSH reads as the current option (found by
#: tests/conformance/test_every_option.py: both change the same ssh -G key),
#: as OpenSSH 10 reads them. What one means differs between versions
#: (SetupTimeout is ServerAliveInterval in OpenSSH 9.6, ConnectTimeout in
#: 10.2; Fedora adds RSAMinSize), so the installed ssh is asked about the
#: keywords a configuration uses (:func:`learn`) and its
#: answer is the one used.
OTHER_KEYWORD_ALIASES = {
    "identityfile2": "identityfile",
    "setuptimeout": "connecttimeout",
    "protocolkeepalives": "serveraliveinterval",
    "pubkeyacceptedkeytypes": "pubkeyacceptedalgorithms",
    "hostbasedkeytypes": "hostbasedacceptedalgorithms",
    "smartcarddevice": "pkcs11provider",
}


def canonical_keyword(keyword: str) -> str:
    """The setting a keyword names: an alias gives its current spelling."""
    lowered = str(keyword).strip().lower()
    return (_LEARNED.get(lowered) or AUTH_KEYWORD_ALIASES.get(lowered)
            or OTHER_KEYWORD_ALIASES.get(lowered, lowered))


#: What the installed ssh said a keyword is read as (:func:`learn`).
_LEARNED: dict = {}


def learned(keyword: str) -> bool:
    return str(keyword).strip().lower() in _LEARNED


#: Keywords the installed ssh says it ignores (retired options).
_IGNORED: set = set()


def learn(keyword: str, keys, ignored: bool = False) -> None:
    """Take the ``ssh -G`` keys a line of *keyword* changed: one key is the
    option the keyword is read as (an old spelling: that option). *ignored*:
    ssh said it ignores the keyword ("Deprecated option", "Unsupported
    option")."""
    keys = set(keys)
    lowered = str(keyword).strip().lower()
    if len(keys) == 1:
        _LEARNED[lowered] = next(iter(keys))
    elif ignored:
        _LEARNED[lowered] = lowered
        _IGNORED.add(lowered)


def ignored_by_openssh(keyword: str) -> bool:
    """Whether the installed ssh said it ignores *keyword* (:func:`learn`)."""
    return str(keyword).strip().lower() in _IGNORED
