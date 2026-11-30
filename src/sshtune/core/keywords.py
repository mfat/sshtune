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


def canonical_keyword(keyword: str) -> str:
    """The setting a keyword names: an alias gives its current spelling."""
    lowered = str(keyword).strip().lower()
    return AUTH_KEYWORD_ALIASES.get(lowered, lowered)
