"""Translation setup. Every user-visible string goes through gettext with
the ``sshtune`` domain; ``N_`` marks strings translated later.

The catalogues: po/*.po, compiled into ``<localedir>`` by an installed
package and into ``sshtune/locale`` for checkouts and the macOS and Windows
bundles (scripts/update-translations.sh).

Python's gettext picks the language from LANGUAGE, LC_ALL, LC_MESSAGES or
LANG. A Linux desktop sets them; a macOS app started from the Finder and a
Windows program usually have none, so there the system's interface language
is asked for and exported as LANGUAGE (GTK's own libintl reads it too).
"""
from __future__ import annotations

import gettext as _gettext
import os
import subprocess
import sys
from typing import Optional

DOMAIN = "sshtune"
_PACKAGE_LOCALEDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locale")
_LOCALE_VARIABLES = ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG")
#: Scripts written right to left (language subtags).
RTL_LANGUAGES = frozenset({"ar", "ckb", "dv", "fa", "he", "ps", "sd", "ug", "ur", "yi"})


def gettext_code(tag: str) -> str:
    """A BCP 47 tag as macOS reports it (``pt-BR``, ``zh-Hans-CN``) in
    gettext's form (``pt_BR``, ``zh_CN``)."""
    parts = tag.replace("_", "-").split("-")
    language = parts[0].lower()
    script = next((p for p in parts[1:] if len(p) == 4), "")
    region = next((p.upper() for p in parts[1:] if len(p) == 2 or p.isdigit()), "")
    if language == "zh" and not region:
        region = "TW" if script.lower() == "hant" else "CN"
    return f"{language}_{region}" if region else language


def system_language() -> Optional[str]:
    """The interface language the system is set to (macOS, Windows), in
    gettext's form, or None."""
    try:
        if sys.platform == "darwin":
            out = subprocess.run(["defaults", "read", "-g", "AppleLanguages"],
                                 capture_output=True, text=True, timeout=5).stdout
            # (\n    "de-DE",\n    "en-US"\n)
            first = next((line.strip().strip('",') for line in out.splitlines()
                          if line.strip().strip('",') not in ("", "(", ")")), "")
            return gettext_code(first) if first else None
        if sys.platform == "win32":
            import ctypes
            import locale

            lcid = ctypes.windll.kernel32.GetUserDefaultUILanguage()
            name = locale.windows_locale.get(lcid)
            return gettext_code(name) if name else None
    except (OSError, ValueError, subprocess.SubprocessError, AttributeError):
        return None
    return None


def ui_language() -> str:
    """The language gettext will use: the first locale variable set."""
    for name in _LOCALE_VARIABLES:
        value = os.environ.get(name, "")
        if value:
            return value.split(":")[0]
    return ""


def bind(localedir: Optional[str] = None) -> None:
    if sys.platform in ("darwin", "win32") and not ui_language():
        code = system_language()
        if code:
            os.environ["LANGUAGE"] = code
    if localedir is None:
        try:
            from .build_config import LOCALEDIR as localedir
        except ImportError:
            localedir = None
    folder = localedir or (_PACKAGE_LOCALEDIR if os.path.isdir(_PACKAGE_LOCALEDIR) else None)
    _gettext.bindtextdomain(DOMAIN, folder)
    _gettext.textdomain(DOMAIN)


def is_rtl(code: str) -> bool:
    tag = code.split(".")[0].split("@")[0].replace("-", "_").split("_")[0].lower()
    return tag in RTL_LANGUAGES


def N_(message: str) -> str:
    """Mark *message* for extraction without translating it here."""
    return message
