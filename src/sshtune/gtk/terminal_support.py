"""Whether the gtkghostty terminal widget can be loaded."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)
_loaded = None


def terminal_module():
    """The GtkGhostty GI module, or None when it is not installed."""
    global _loaded
    if _loaded is None:
        try:
            import gi

            gi.require_version("GtkGhostty", "1")
            from gi.repository import GtkGhostty

            _loaded = GtkGhostty
        except (ImportError, ValueError):
            logger.info("gtkghostty is not available: no Test Terminal", exc_info=True)
            _loaded = False
    return _loaded or None
