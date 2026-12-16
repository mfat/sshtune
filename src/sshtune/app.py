"""The sshtune application: one editor window per configuration root."""
from __future__ import annotations

import argparse
import logging
import os
import sys
from gettext import gettext as _, ngettext
from typing import List, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import __version__, i18n  # noqa: E402
from .backend import LocalBackend  # noqa: E402
from .core.store import display_name  # noqa: E402
from .core.trust import root_key  # noqa: E402
from .errors import SshtuneError  # noqa: E402
from .gtk import connection_test_messages as messages  # noqa: E402
from .gtk.advanced_config_window import AdvancedConfigWindow, icon_or_label  # noqa: E402
from .gtk.terminal_support import terminal_module  # noqa: E402
from .platform.detect import is_macos  # noqa: E402
from .platform.paths import openssh_user_dir  # noqa: E402
from .settings import Settings  # noqa: E402

APP_ID = os.environ.get("SSHTUNE_APP_ID", "io.github.mfat.sshtune")
_ICONS = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "icons")
RECENT_KEY = "recent_roots"
RECENT_LIMIT = 10


def default_root() -> str:
    return str(openssh_user_dir() / "config")


class EditorWindow(AdvancedConfigWindow):
    """The editor as an application window, titled after its file."""

    def __init__(self, app: "SshtuneApplication", backend: LocalBackend, settings: Settings) -> None:
        self._app = app
        self._settings = settings
        self._root_name = display_name(backend.store.root_path)
        super().__init__(None, backend)
        self.set_application(app)
        self._host_dirty_changed()
        # An Adw.Window is no action map: the "win" actions get a group.
        actions = Gio.SimpleActionGroup()
        allowed = Gio.SimpleAction.new("allowed-commands", None)
        allowed.connect("activate", lambda *_a: self.show_allowed_commands())
        actions.add_action(allowed)
        versions = Gio.SimpleAction.new("earlier-versions", None)
        versions.connect("activate", lambda *_a: self.show_earlier_versions())
        actions.add_action(versions)
        for name, mode in (("quick-check", "quick"), ("test-terminal", "terminal")):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", lambda *_a, m=mode: self.start_test(m))
            actions.add_action(action)
        if terminal_module() is None:
            actions.lookup_action("test-terminal").set_enabled(False)
        self.insert_action_group("win", actions)

    @property
    def root_path(self) -> str:
        return str(self._client.store.root_path)

    def _host_header_end(self, header) -> None:
        self.menu_button = Gtk.MenuButton(
            icon_name="open-menu-symbolic", tooltip_text=_("Main Menu"),
            menu_model=self._app.main_menu,
        )
        self.menu_button.set_primary(True)
        header.pack_end(self.menu_button)
        tests = Gio.Menu()
        tests.append(_("Quick Check"), "win.quick-check")
        tests.append(_("Test Terminal"), "win.test-terminal")
        self.test_button = Gtk.MenuButton(
            child=icon_or_label("execute-to-symbolic", _("Test"), self._narrow_icons),
            always_show_arrow=True, menu_model=tests,
            tooltip_text=_("Connect to the host being checked, with this draft")
            if terminal_module() is not None else messages.no_terminal_text(),
        )
        header.pack_end(self.test_button)

    def start_test(self, mode: str, host: str = "") -> None:
        """Test *host* (by default the host being checked) with the draft
        as it is now."""
        from .core.target import parse_target
        from .gtk.connection_test_window import ConnectionTestWindow

        target = parse_target(host or self.target_text())
        if not target.host or any(c.isspace() for c in target.host):
            self._toasts.add_toast(Adw.Toast.new(messages.no_host_text()))
            return
        window = ConnectionTestWindow(
            self, mode, target, lambda: (self.editor.text, self._file),
        )
        window.set_application(self._app)
        window.present()
        window.start()

    def _host_dirty_changed(self) -> None:
        name = getattr(self, "_root_name", "")
        title = f"{name} — sshtune" if name else "sshtune"
        if getattr(self, "editor", None) is not None and self.dirty:
            title = "• " + title
        if self.get_title() != title:
            self.set_title(title)

    # -- Earlier Versions ----------------------------------------------------

    def show_earlier_versions(self) -> Adw.Dialog:
        """The versions of the file on screen that saves replaced, newest
        first; one restored comes back as an unsaved draft."""
        dialog = Adw.Dialog(title=_("Earlier Versions"), content_width=520)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(description=GLib.markup_escape_text(_(
            "Each save keeps the version it replaces. A version restored opens "
            "as unsaved changes: look it over, then save it, or undo."
        )))
        page.add(group)
        toolbar.set_content(page)
        dialog.set_child(toolbar)
        try:
            versions = self._client.store.list_backups(self._file)
        except SshtuneError:
            versions = None
        if not versions:
            group.add(Adw.ActionRow(title=GLib.markup_escape_text(
                _("No earlier versions of this file were kept.") if versions is not None
                else _("The earlier versions could not be read.")
            )))
        for version in versions or ():
            when = GLib.DateTime.new_from_unix_local(int(version.saved))
            row = Adw.ActionRow(
                title=when.format("%x %X") if when is not None else version.id,
                subtitle=ngettext("{count} byte", "{count} bytes", version.size).format(
                    count=version.size),
            )
            restore = Gtk.Button(label=_("Restore"), valign=Gtk.Align.CENTER)
            restore.connect("clicked", lambda _b, v=version: chosen(v))
            row.add_suffix(restore)
            group.add(row)

        def chosen(version) -> None:
            try:
                text = self._client.store.backup_text(version)
            except SshtuneError:
                self._toasts.add_toast(Adw.Toast.new(
                    _("The earlier version could not be read.")
                ))
                return
            dialog.close()
            self.restore_version(text)

        dialog.present(self)
        return dialog

    # -- Allowed Commands ----------------------------------------------------

    def show_allowed_commands(self) -> None:
        """The Match exec commands allowed for this configuration, each of
        which can be taken back."""
        dialog = Adw.Dialog(title=_("Allowed Commands"), content_width=560)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(Adw.HeaderBar())
        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup(
            description=GLib.markup_escape_text(_(
                "Commands this configuration runs when OpenSSH reads it "
                "(Match exec), allowed word for word. A command taken back is "
                "asked about again before it runs."
            )),
        )
        page.add(group)
        toolbar.set_content(page)
        dialog.set_child(toolbar)
        rows: List[Gtk.Widget] = []

        def fill() -> None:
            for row in rows:
                group.remove(row)
            rows.clear()
            commands = self._client.trusted_commands()
            if not commands:
                empty = Adw.ActionRow(title=GLib.markup_escape_text(
                    _("No commands are allowed for this configuration.")
                ))
                group.add(empty)
                rows.append(empty)
                return
            for command in commands:
                row = Adw.ActionRow(title=GLib.markup_escape_text(command))
                row.add_css_class("monospace")
                row.set_title_lines(4)
                remove = Gtk.Button(
                    icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER,
                    tooltip_text=_("Take Back"),
                )
                remove.add_css_class("flat")
                remove.connect("clicked", lambda _b, c=command: take_back([c]))
                row.add_suffix(remove)
                group.add(row)
                rows.append(row)

        def take_back(commands) -> None:
            try:
                self._client.trust.forget(self._client.store.root_path, commands)
            except OSError:
                logging.getLogger(__name__).error("Could not save trust", exc_info=True)
            fill()
            self.trust_changed()

        fill()
        dialog.present(self)


class SshtuneApplication(Adw.Application):
    def __init__(self, roots: List[str]) -> None:
        super().__init__(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)
        self._roots = roots
        self._settings: Optional[Settings] = None
        self.main_menu = Gio.Menu()
        self._recent_section = Gio.Menu()

    # -- start-up ----------------------------------------------------------------

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        if display is not None:
            Gtk.IconTheme.get_for_display(display).add_search_path(_ICONS)
        self._settings = Settings()
        Gtk.Window.set_default_icon_name(APP_ID if APP_ID == "io.github.mfat.sshtune"
                                         else "io.github.mfat.sshtune")
        # Cmd on macOS, as every Mac app; GTK names it Meta there.
        primary = "<Meta>" if is_macos() else "<Control>"
        self._add_action("open", self._on_open, [f"{primary}o"])
        self._add_action("open-default", lambda *_a: self.open_root(default_root()))
        self._add_action("about", self._on_about)
        self._add_action("quit", lambda *_a: self._quit(), [f"{primary}q"])
        recent = Gio.SimpleAction.new("open-recent", GLib.VariantType.new("s"))
        recent.connect("activate", lambda _a, value: self.open_root(value.get_string()))
        self.add_action(recent)

        files = Gio.Menu()
        files.append(_("Open…"), "app.open")
        files.append(_("Open ~/.ssh/config"), "app.open-default")
        self.main_menu.append_section(None, files)
        self.main_menu.append_section(_("Recent"), self._recent_section)
        trust = Gio.Menu()
        trust.append(_("Earlier Versions…"), "win.earlier-versions")
        trust.append(_("Allowed Commands…"), "win.allowed-commands")
        self.main_menu.append_section(None, trust)
        about = Gio.Menu()
        about.append(_("About sshtune"), "app.about")
        about.append(_("Quit"), "app.quit")
        self.main_menu.append_section(None, about)
        self._fill_recent()

    def _add_action(self, name, callback, accels=None) -> None:
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", callback)
        self.add_action(action)
        if accels:
            self.set_accels_for_action(f"app.{name}", accels)

    def do_activate(self) -> None:
        for root in self._roots:
            self.open_root(root)

    # -- windows -------------------------------------------------------------------

    def window_for(self, root: str) -> Optional[EditorWindow]:
        key = root_key(root)
        for window in self.get_windows():
            if isinstance(window, EditorWindow) and root_key(window.root_path) == key:
                return window
        return None

    def open_root(self, root: str) -> EditorWindow:
        """Show the configuration at *root*: its window if it has one."""
        root = os.path.abspath(os.path.expanduser(root))
        window = self.window_for(root)
        if window is None:
            window = EditorWindow(self, LocalBackend(root), self._settings)
        window.present()
        self._remember(root)
        return window

    def _quit(self) -> None:
        for window in list(self.get_windows()):
            window.close()

    # -- recent configurations ---------------------------------------------------

    def recent_roots(self) -> List[str]:
        value = self._settings.get_setting(RECENT_KEY, []) if self._settings else []
        return [r for r in value if isinstance(r, str)] if isinstance(value, list) else []

    def _remember(self, root: str) -> None:
        if self._settings is None:
            return
        roots = [root] + [r for r in self.recent_roots() if root_key(r) != root_key(root)]
        try:
            self._settings.set_setting(RECENT_KEY, roots[:RECENT_LIMIT])
        except OSError:
            logging.getLogger(__name__).warning("Recent list not saved", exc_info=True)
        self._fill_recent()

    def _fill_recent(self) -> None:
        self._recent_section.remove_all()
        for root in self.recent_roots():
            item = Gio.MenuItem.new(display_name(root), None)
            item.set_action_and_target_value("app.open-recent", GLib.Variant.new_string(root))
            self._recent_section.append_item(item)

    # -- actions -----------------------------------------------------------------------

    def _on_open(self, *_args) -> None:
        dialog = Gtk.FileDialog(title=_("Open SSH Configuration"))
        folder = openssh_user_dir()
        if folder.is_dir():
            dialog.set_initial_folder(Gio.File.new_for_path(str(folder)))
        parent = self.get_active_window()

        def chosen(source, result) -> None:
            try:
                file = source.open_finish(result)
            except GLib.Error:
                return                          # dismissed
            path = file.get_path() if file is not None else None
            if path:
                self.open_root(path)

        dialog.open(parent, None, chosen)

    def _on_about(self, *_args) -> None:
        about = Adw.AboutDialog(
            application_name="sshtune",
            application_icon="io.github.mfat.sshtune",
            version=__version__,
            developer_name="mFat",
            license_type=Gtk.License.GPL_3_0,
            website="https://github.com/mfat/sshtune",
            issue_url="https://github.com/mfat/sshtune/issues",
            comments=_("Edit, inspect and test OpenSSH client configuration."),
        )
        about.present(self.get_active_window())


def main(argv: Optional[List[str]] = None) -> int:
    i18n.bind()                     # before any text, the --help texts included
    parser = argparse.ArgumentParser(
        prog="sshtune",
        description=_("Edit, inspect and test OpenSSH client configuration."),
        epilog=_("Also: sshtune check HOST, sshtune lint (see --help of each)."),
    )
    parser.add_argument(
        "config", nargs="*",
        help=_("configuration file to open (default: ~/.ssh/config)"),
    )
    parser.add_argument("--verbose", action="store_true", help=_("log debug messages"))
    parser.add_argument("--version", action="version", version=f"sshtune {__version__}")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.WARNING)
    if i18n.is_rtl(i18n.ui_language()):
        # Persian and the like: GTK takes its direction from its own
        # catalogue, which follows neither a LANGUAGE sshtune set (macOS,
        # Windows) nor a language GTK has no translation for.
        Gtk.Widget.set_default_direction(Gtk.TextDirection.RTL)
    roots = args.config or [default_root()]
    return SshtuneApplication(
        [os.path.abspath(os.path.expanduser(r)) for r in roots]
    ).run([sys.argv[0]])
