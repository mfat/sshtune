"""Translation setup. Every user-visible string goes through gettext with
the ``sshtune`` domain; ``N_`` marks strings translated later."""
from __future__ import annotations

import gettext as _gettext
import os
from typing import Optional

DOMAIN = "sshtune"
_PACKAGE_LOCALEDIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "locale")


def bind(localedir: Optional[str] = None) -> None:
    if localedir is None:
        try:
            from .build_config import LOCALEDIR as localedir
        except ImportError:
            localedir = None
    folder = localedir or (_PACKAGE_LOCALEDIR if os.path.isdir(_PACKAGE_LOCALEDIR) else None)
    _gettext.bindtextdomain(DOMAIN, folder)
    _gettext.textdomain(DOMAIN)


def N_(message: str) -> str:
    """Mark *message* for extraction without translating it here."""
    return message
