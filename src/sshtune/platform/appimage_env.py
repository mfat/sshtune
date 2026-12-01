"""Keep the AppImage's own environment away from the programs sshtune starts.

AppRun (packaging/appimage/AppRun) sets what the bundled GTK can only find
through the environment: typelib, GIO module, schema and pixbuf paths. That
is right for the bundled interpreter and wrong for the user's ssh, and for
what ssh starts in turn (ProxyCommand, Match exec, LocalCommand, the shell
of a test session). AppRun records what it changed: ``SSHTUNE_APPIMAGE_VARS``
names every variable it set, ``SSHTUNE_APPIMAGE_HOST_<NAME>`` holds a host
value it replaced (absent when the host had none). Outside the AppImage none
of these exist and :func:`host_environment` returns the environment as is.

The same scheme as SSH Pilot's appimage_env.py, without its spawn hook:
sshtune starts nothing but ssh, and passes this environment each time.
"""
from __future__ import annotations

import os
from typing import Mapping, Optional

VARS_KEY = "SSHTUNE_APPIMAGE_VARS"
HOST_PREFIX = "SSHTUNE_APPIMAGE_HOST_"
_BOOKKEEPING_PREFIX = "SSHTUNE_APPIMAGE_"


def host_environment(env: Optional[Mapping[str, str]] = None) -> dict:
    """*env* (default: this process's) with every AppRun-made change undone."""
    result = dict(os.environ if env is None else env)
    managed = (result.get(VARS_KEY) or "").split()
    for name in managed:
        saved = result.get(HOST_PREFIX + name)
        if saved is None:
            result.pop(name, None)
        else:
            result[name] = saved
    for key in list(result):
        if key.startswith(_BOOKKEEPING_PREFIX):
            del result[key]
    return result
