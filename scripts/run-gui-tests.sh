#!/bin/sh
# Run the real-GTK tests on a private Xvfb display with scratch settings.
# Never the desktop session: WAYLAND_DISPLAY is unset and GDK uses X11.
#
#   scripts/run-gui-tests.sh [pytest args]
set -eu
cd "$(dirname "$0")/.."
# A locally built gtkghostty, for the Test Terminal tests (else they skip).
GG="${GTKGHOSTTY_BUILD:-$HOME/GitHub/gtkghostty/_build-local/src}"
VT="${LIBGHOSTTY_VT_LIB:-$HOME/.local/opt/ghostty-vt/lib}"
if [ -f "$GG/GtkGhostty-1.typelib" ]; then
    export GI_TYPELIB_PATH="$GG${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
    export LD_LIBRARY_PATH="$GG:$VT${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
# One process: GTK wants its tests on one main thread (-n0 where
# pytest-xdist is installed; without it there is nothing to turn off).
serial=
if python3 -c "import xdist" 2>/dev/null; then serial=-n0; fi
# The connection tests against the auth rig run with SSHTUNE_RIG=1.
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
exec env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GSK_RENDERER=cairo \
    SSHTUNE_GUI_TESTS=1 SSHTUNE_APP_ID=io.github.mfat.sshtune.Tests \
    XDG_CONFIG_HOME="$scratch/config" XDG_DATA_HOME="$scratch/data" \
    xvfb-run --auto-servernum --server-args="-screen 0 1400x900x24" \
    python3 -m pytest -p no:hypothesispytest $serial tests/gui "$@"
