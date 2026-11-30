"""The sshtune application: one editor window per configuration root."""
from __future__ import annotations

import argparse
import logging
import os
import sys
from gettext import gettext as _
from typing import List, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, Gtk  # noqa: E402

from . import i18n  # noqa: E402
from .backend import LocalBackend  # noqa: E402
from .core.store import display_name  # noqa: E402
from .gtk.advanced_config_window import AdvancedConfigWindow  # noqa: E402
from .platform.paths import openssh_user_dir  # noqa: E402
from .settings import Settings  # noqa: E402

APP_ID = os.environ.get("SSHTUNE_APP_ID", "io.github.mfat.sshtune")
_ICONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "icons")


class EditorWindow(AdvancedConfigWindow):
    """The editor as an application window, titled after its file."""

    def __init__(self, app: Adw.Application, backend: LocalBackend, settings: Settings) -> None:
        self._settings = settings
        self._root_name = display_name(backend.store.root_path)
        super().__init__(None, backend)
        self.set_application(app)
        self._host_dirty_changed()

    def _app_config(self):
        return self._settings

    def _host_dirty_changed(self) -> None:
        name = getattr(self, "_root_name", "")
        title = f"{name} — sshtune" if name else "sshtune"
        if getattr(self, "editor", None) is not None and self.dirty:
            title = "• " + title
        if self.get_title() != title:
            self.set_title(title)


class SshtuneApplication(Adw.Application):
    def __init__(self, roots: List[str]) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self._roots = roots
        self._settings: Optional[Settings] = None

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.IconTheme.get_for_display(display).add_search_path(_ICONS)
        self._settings = Settings()
        quit_action = Gio.SimpleAction.new("quit", None)
        quit_action.connect("activate", lambda *_a: self._quit())
        self.add_action(quit_action)
        self.set_accels_for_action("app.quit", ["<Control>q"])

    def _quit(self) -> None:
        for window in list(self.get_windows()):
            window.close()

    def do_activate(self) -> None:
        for root in self._roots:
            EditorWindow(self, LocalBackend(root), self._settings).present()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        prog="sshtune", description=_("Edit, inspect and test OpenSSH client configuration.")
    )
    parser.add_argument(
        "config", nargs="*",
        help=_("configuration file to open (default: ~/.ssh/config)"),
    )
    parser.add_argument("--verbose", action="store_true", help=_("log debug messages"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)
    i18n.bind()
    roots = args.config or [str(openssh_user_dir() / "config")]
    return SshtuneApplication([os.path.abspath(os.path.expanduser(r)) for r in roots]).run([sys.argv[0]])
