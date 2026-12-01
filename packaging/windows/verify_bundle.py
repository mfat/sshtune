#!/usr/bin/env python3
"""Check a built Windows app folder holds what the app loads at run time.

PyInstaller's GI hooks skip typelibs silently when GIRepository cannot find
them, so a bundle can build and then fail on first launch. This fails the
build instead. Adapted from SSH Pilot's verify_bundle.py.

    python packaging/windows/verify_bundle.py build/windows/dist/sshtune
"""
from __future__ import annotations

import sys
from pathlib import Path

REQUIRED_FILES = [
    "sshtune.exe",
    "sshtune-cli.exe",
    # The Test Terminal: the widget and the libghostty-vt it links.
    "_internal/gtkghostty-1.dll",
    "_internal/ghostty-vt.dll",
    "_internal/share/licenses/gtkghostty/COPYING",
    "_internal/share/licenses/gtkghostty/NOTICE",
    "_internal/share/licenses/sshtune/LICENSE",
]
REQUIRED_TYPELIBS = ["Gtk-4.0", "Gdk-4.0", "Adw-1", "GtkSource-5", "Pango-1.0",
                     "GdkPixbuf-2.0", "Gio-2.0", "GtkGhostty-1"]
REQUIRED_GLOBS = [
    ("GSettings schemas", "_internal/share/glib-2.0/schemas/gschemas.compiled"),
    ("pixbuf loaders cache", "_internal/lib/gdk-pixbuf/loaders.cache"),
    ("app icon", "_internal/sshtune/data/icons/hicolor/scalable/apps/io.github.mfat.sshtune.svg"),
    ("translations", "_internal/sshtune/locale/*/LC_MESSAGES/sshtune.mo"),
]


def main(argv=None) -> int:
    root = Path((argv or sys.argv[1:] or ["build/windows/dist/sshtune"])[0])
    problems = [f"missing {relative}" for relative in REQUIRED_FILES
                if not (root / relative).is_file()]
    typelib_dirs = list(root.glob("_internal/**/girepository-1.0")) + list(root.glob("_internal/gi_typelibs"))
    found = {path.stem for directory in typelib_dirs for path in directory.glob("*.typelib")}
    problems += [f"missing typelib {name}" for name in REQUIRED_TYPELIBS if name not in found]
    problems += [f"missing {label} ({pattern})" for label, pattern in REQUIRED_GLOBS
                 if not list(root.glob(pattern))]
    if problems:
        print("Bundle check failed:\n  " + "\n  ".join(problems))
        return 1
    size = sum(path.stat().st_size for path in root.rglob("*") if path.is_file())
    print(f"Bundle OK: {root} ({size / (1 << 20):.1f} MiB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
