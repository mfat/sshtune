"""Whether the gtkghostty terminal widget can be loaded."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
_loaded = None

#: The bundled copy's libraries, dependency first (meson option gtkghostty).
_BUNDLED_LIBRARIES = ("libghostty-vt.so.1", "libgtkghostty-1.so.0")


def _use_bundled_widget() -> None:
    """Prefer the copy a Linux package installed in <libdir>/sshtune. A
    checkout or pip install has none: GI then looks where it always does
    (GI_TYPELIB_PATH, scripts/run-dev.sh)."""
    import os

    try:
        from ..build_config import GTKGHOSTTY_LIBDIR as libdir
    except ImportError:
        return
    if not libdir or not os.path.isdir(libdir):
        return
    from ..private_gi import use_private_libdir

    present = [name for name in _BUNDLED_LIBRARIES if os.path.exists(os.path.join(libdir, name))]
    use_private_libdir(libdir, present)


def terminal_module():
    """The GtkGhostty GI module, or None when it is not installed."""
    global _loaded
    if _loaded is None:
        try:
            _use_bundled_widget()
            import gi

            gi.require_version("GtkGhostty", "1")
            from gi.repository import GtkGhostty

            _loaded = GtkGhostty
            # The packaging smoke tests look for this line (--verbose).
            logger.debug("gtkghostty loaded from %s", getattr(GtkGhostty, "__path__", "?"))
        except (ImportError, ValueError, OSError):
            logger.info("gtkghostty is not available: no Test Terminal", exc_info=True)
            _loaded = False
    return _loaded or None
