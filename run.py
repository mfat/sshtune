#!/usr/bin/env python3
"""Run sshtune from the source tree: ``python run.py [path/to/config]``.

The same as scripts/run-dev.sh: a locally built gtkghostty is used for the
Test Terminal when there is one (GTKGHOSTTY_BUILD, LIBGHOSTTY_VT_LIB to
override): ~/GitHub/gtkghostty/_build-local/src and
~/.local/opt/ghostty-vt/lib.
"""
import os
import runpy
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expanduser("~")
GG = os.environ.get("GTKGHOSTTY_BUILD") or os.path.join(HOME, "GitHub/gtkghostty/_build-local/src")
VT = os.environ.get("LIBGHOSTTY_VT_LIB") or os.path.join(HOME, ".local/opt/ghostty-vt/lib")


def _prepend(name: str, *paths: str) -> bool:
    """Put *paths* first in the variable *name*; True if it changed."""
    old = os.environ.get(name, "")
    parts = old.split(os.pathsep) if old else []
    missing = [p for p in paths if p not in parts]
    if missing:
        os.environ[name] = os.pathsep.join(missing + parts)
    return bool(missing)


if os.path.isfile(os.path.join(GG, "GtkGhostty-1.typelib")):
    _prepend("GI_TYPELIB_PATH", GG)
    # The dynamic loader reads LD_LIBRARY_PATH when the process starts:
    # changed, it takes a new start of this script to apply.
    libs = sys.platform.startswith("linux") and _prepend("LD_LIBRARY_PATH", GG, VT)
    if libs:
        os.execv(sys.executable, [sys.executable, os.path.abspath(__file__)] + sys.argv[1:])

# Never the checkout's parent folder: only the source tree.
sys.path.insert(0, os.path.join(HERE, "src"))
sys.argv[0] = "sshtune"
runpy.run_module("sshtune", run_name="__main__", alter_sys=True)
