#!/bin/sh
# Run sshtune from the source tree, with a locally built gtkghostty when
# there is one (GTKGHOSTTY_BUILD, LIBGHOSTTY_VT_LIB to override):
#   ~/GitHub/gtkghostty/_build-local/src and ~/.local/opt/ghostty-vt/lib.
cd "$(dirname "$0")/.."
GG="${GTKGHOSTTY_BUILD:-$HOME/GitHub/gtkghostty/_build-local/src}"
VT="${LIBGHOSTTY_VT_LIB:-$HOME/.local/opt/ghostty-vt/lib}"
if [ -f "$GG/GtkGhostty-1.typelib" ]; then
    export GI_TYPELIB_PATH="$GG${GI_TYPELIB_PATH:+:$GI_TYPELIB_PATH}"
    export LD_LIBRARY_PATH="$GG:$VT${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
fi
PYTHONPATH=src exec python3 -m sshtune "$@"
