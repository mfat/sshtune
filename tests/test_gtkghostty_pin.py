"""The bundled gtkghostty is a release, recorded, with what the build needs."""
from __future__ import annotations

import re
from pathlib import Path

VENDORED = Path(__file__).resolve().parents[1] / "subprojects" / "gtkghostty"
FETCH_GTK = Path(__file__).resolve().parents[1] / "scripts" / "fetch-gtk.py"


def test_a_tagged_release_is_vendored():
    url, commit, tag = (VENDORED / "VENDORED").read_text().splitlines()[:3]
    assert url == "https://github.com/mfat/gtkghostty"
    assert re.fullmatch(r"[0-9a-f]{40}", commit)
    assert re.fullmatch(r"v\d+\.\d+\.\d+", tag), "an untagged commit is vendored"


def test_the_vendored_tree_is_buildable_and_licensed():
    for name in ("meson.build", "meson_options.txt", "COPYING", "NOTICE",
                 "src/gtk-ghostty-terminal.c", "src/gtk-ghostty-pty.c"):
        assert (VENDORED / name).is_file(), name
    assert "private_libdir" in (VENDORED / "meson_options.txt").read_text()


def test_windows_build_uses_the_same_release():
    """Windows downloads gtkghostty's prebuilt zip (scripts/fetch-gtk.py);
    scripts/update-gtkghostty.sh vX.Y.Z sets both."""
    tag = (VENDORED / "VENDORED").read_text().splitlines()[2]
    text = FETCH_GTK.read_text()
    version = re.search(r'^GTKGHOSTTY_VERSION = "([^"]+)"$', text, re.M).group(1)
    assert tag == f"v{version}"
    assert re.search(r'^GTKGHOSTTY_SHA256: str \| None = "[0-9a-f]{64}"$', text, re.M)
