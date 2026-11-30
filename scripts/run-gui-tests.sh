#!/bin/sh
# Run the real-GTK tests on a private Xvfb display with scratch settings.
# Never the desktop session: WAYLAND_DISPLAY is unset and GDK uses X11.
#
#   scripts/run-gui-tests.sh [pytest args]
set -eu
cd "$(dirname "$0")/.."
scratch=$(mktemp -d)
trap 'rm -rf "$scratch"' EXIT
exec env -u WAYLAND_DISPLAY GDK_BACKEND=x11 GSK_RENDERER=cairo \
    SSHTUNE_GUI_TESTS=1 SSHTUNE_APP_ID=io.github.mfat.sshtune.Tests \
    XDG_CONFIG_HOME="$scratch/config" XDG_DATA_HOME="$scratch/data" \
    xvfb-run --auto-servernum --server-args="-screen 0 1400x900x24" \
    python3 -m pytest -p no:hypothesispytest -n0 tests/gui "$@"
