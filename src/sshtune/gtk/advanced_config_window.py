"""Advanced Configuration: the SSH configuration as OpenSSH reads it.

Sidebar: the blocks of the configuration in file order (the order OpenSSH
reads them in), grouped by file; dragged to reorder. Content: the block
selected, in one of three views:

* **Structured**: the block's options as fields, each empty one showing in
  grey what OpenSSH will use instead and where that comes from;
* **Effective**: what OpenSSH uses for the host being checked (``ssh -G``),
  and the line behind each value;
* **Raw**: the text of the file, the block's lines marked.

The host being checked is the host the selected block names, unless the
window keeps another in question (a source followed, a host name searched
for, ``go_to`` with *pin*) until a block is picked in the sidebar.

Nothing here decides what applies. Every answer comes from the backend,
which asks OpenSSH (``ssh -G``) about the draft in the context ``ssh``
would read the saved file in: see :mod:`sshtune.core.ssh_config_draft`. The
window never touches the file: it loads and saves text through the backend
(:class:`sshtune.backend.LocalBackend`).

The window is a few parts with one job each:

* :class:`~sshtune.core.advanced_config_model.DraftEditor` (no GTK): the draft,
  its text, every edit and the undo history;
* :class:`~sshtune.gtk.advanced_config_sidebar.BlockSidebar`: the blocks;
* :class:`~sshtune.gtk.advanced_config_structured_view.StructuredView`,
  :class:`~sshtune.gtk.advanced_config_effective_view.EffectiveView` and
  :class:`~sshtune.gtk.advanced_config_raw_view.RawView`: the three views,
  updated in place.

This module is the controller between them: it turns gestures into edits,
asks the backend, and hands each answer to the views.
"""
from __future__ import annotations

import os

import logging
import threading
from gettext import gettext as _
from typing import Callable, List, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from ..core import advanced_config_fields as fields  # noqa: E402
from .advanced_config_effective_view import Answer, EffectiveView  # noqa: E402
from ..core.advanced_config_model import (  # noqa: E402
    first_host_name,
    plain_host_names,
    sample_hosts,
    DraftEditor,
    Refusal,
)
from .advanced_config_raw_view import RawView  # noqa: E402
from .advanced_config_sidebar import BlockSidebar, block_matches  # noqa: E402
from .advanced_config_structured_view import AnswerView, StructuredView  # noqa: E402
from ..errors import ErrorCode, SshtuneError  # noqa: E402
from ..models import (  # noqa: E402
    EvaluateSshConfigDraftRequest,
    SaveSshConfigTextRequest,
    SshConfigDraftEvaluation,
)
from . import advanced_config_messages as messages  # noqa: E402
from ..core.ssh_config_blocks import GLOBAL, HOST, LineMap  # noqa: E402
from ..core.ssh_config_document import declared_hosts
from ..core.target import parse_target  # noqa: E402

logger = logging.getLogger(__name__)

_EVALUATE_DELAY_MS = 250
_HISTORY_DELAY_MS = 700
#: Asked about when saving: OpenSSH reads every line whatever the host, so a
#: name no block mentions is enough to learn whether it accepts the text.
_CHECK_HOST = "sshtune-config-check"

#: Below this width the sidebar folds away and the view switcher moves to
#: the bottom of the window.
#: Below this the sidebar folds away: the Effective page needs ~665 px
#: (its summary tiles) and the sidebar at least 220, so at 760-885 px
#: the content did not fit (found by the GUI tests at 800 px).
_NARROW_BELOW = 900
#: The narrowest the window goes: what its narrow layout needs (the header
#: bar and the Directives page at most; tests/gui/test_window.py checks
#: every page against it). Narrower, content was cut off (#10).
_MIN_WIDTH, _MIN_HEIGHT = 520, 420

#: How long the draft must have stood before its hosts are asked about ahead
#: of time, and how many of them are: beyond that, a host is asked about
#: when it is selected.
_PREFETCH_DELAY_MS = 350
_PREFETCH_HOSTS = 150

PAGES = ("structured", "effective", "raw")
#: Settings' page of SSH options (PreferencesWindow._page_id("SSH Options")).

_CSS = """
.advcfg-context { padding: 12px 16px 0 16px; }
.advcfg-title-card { padding: 0; }
/* The card is libadwaita's .osd (dark, partly see-through, light text,
   white accent); dimmer while the block is off. */
.advcfg-card-band { padding: 12px 12px 12px 18px; border-radius: 12px;
  box-shadow: 0 1px 3px 1px alpha(black, 0.07), 0 2px 6px 2px alpha(black, 0.03); }
.advcfg-card-band.advcfg-band-off > * { opacity: 0.55; }
.advcfg-card-band .dim-label { opacity: 0.8; }
.advcfg-card-band .advcfg-kind-connection { color: @blue_1; opacity: 1; }
.advcfg-card-band .advcfg-kind-pattern { color: @green_1; opacity: 1; }
.advcfg-card-band .advcfg-kind-match_rule { color: @purple_1; opacity: 1; }
.advcfg-card-band .advcfg-kind-all_hosts { color: alpha(white, 0.75); opacity: 1; }
.advcfg-card-band button.flat:hover { background-color: alpha(currentColor, 0.15); }
.advcfg-card-band switch { background-color: alpha(white, 0.3); }
.advcfg-card-band switch:checked { background-color: alpha(white, 0.45); }
.advcfg-card-band switch slider { background-color: white; }
.advcfg-card-body { padding: 10px 0 0 0; }
.advcfg-card-title { font-size: 1.3em; font-weight: bold; }
/* The hosts a Host block names: links to the Test Terminal, in the title's
   own colour, underlined under the pointer. */
.advcfg-card-title.advcfg-host-links link { color: inherit; text-decoration-line: none; }
.advcfg-card-title.advcfg-host-links link:hover { text-decoration-line: underline; }
.advcfg-block-list:drop(active) { box-shadow: none; }
.advcfg-block-list > row.advcfg-file-row { min-height: 0; }
.advcfg-flash { outline: 2px solid @accent_color; outline-offset: 2px; }
.advcfg-drag-handle { opacity: 0.45; }
row:hover .advcfg-drag-handle { opacity: 0.9; }
.advcfg-chip { padding: 2px 10px; border-radius: 999px; font-size: 0.9em; }
.advcfg-block-head { margin-bottom: 6px; }
.advcfg-comment { font-style: italic; color: alpha(currentColor, 0.6); font-family: monospace; }
.advcfg-disabled-note { color: @warning_color; font-weight: 600; }
.advcfg-dimmed { opacity: 0.55; }
/* Effective's summary: no card of its own; its line and tiles sit on the
   page, as the tiles under the title card do on the Directives view. */
.advcfg-summary { padding: 0; }
.advcfg-tile { padding: 8px 12px; border-radius: 8px;
  background-color: alpha(@accent_bg_color, 0.07); box-shadow: inset 0 0 0 1px alpha(@accent_bg_color, 0.14); }
flowboxchild:hover .advcfg-tile { background-color: alpha(@accent_bg_color, 0.13); }
flowboxchild { padding: 0; border-radius: 8px; }
.advcfg-tile-icon, .advcfg-tile-title { color: @accent_color; }
.advcfg-tile.advcfg-attn-error { color: inherit; background-color: alpha(@error_color, 0.06);
  box-shadow: inset 0 0 0 1px alpha(@error_color, 0.22); }
.advcfg-tile.advcfg-attn-purple { color: inherit; background-color: alpha(@purple_3, 0.07);
  box-shadow: inset 0 0 0 1px alpha(@purple_3, 0.22); }
.advcfg-dot { min-width: 8px; min-height: 8px; border-radius: 999px; }
/* Drag and drop of lines and blocks, as GNOME's lists do it: the carried
   row's copy, and the room opened where it would land. */
.advcfg-lifted-row { background-color: @card_bg_color; border-radius: 6px;
  box-shadow: 0 2px 8px alpha(black, 0.25); }
.advcfg-lifted-row > row { padding: 0; }
row.advcfg-drop-gap { background: none; min-height: 0; padding: 0; }
button.advcfg-fix { min-height: 22px; padding: 0 10px; font-size: 0.85em; border-radius: 999px; }
.advcfg-dot.advcfg-attn-error { background-color: @error_color; }
.advcfg-dot.advcfg-attn-purple { background-color: @purple_3; }
.advcfg-row-flash { background-color: alpha(@accent_bg_color, 0.18); }
.advcfg-effective-list { background: none; }
/* Effective's chips, pinned over the page once it scrolls past them. */
.advcfg-pinned { background: @window_bg_color; padding: 8px 16px;
                 box-shadow: 0 1px alpha(@borders, 0.8); }
.advcfg-effective-list > row { padding: 0; }
.advcfg-cell { padding: 9px 14px; min-height: 30px; }
.advcfg-explicit { font-weight: bold; }
.advcfg-attn-error { color: @error_color; }
.advcfg-attn-purple { color: @purple_3; }
.advcfg-cell.advcfg-attn-error {
  color: inherit; background-color: alpha(@error_color, 0.07); box-shadow: inset 3px 0 0 0 @error_color; }
.advcfg-cell.advcfg-attn-purple {
  color: inherit; background-color: alpha(@purple_3, 0.08); box-shadow: inset 3px 0 0 0 @purple_3; }
.advcfg-chip-attention:not(:checked) { color: @error_color; }
entry.warning { color: @warning_color; }
"""
_css_installed = False


def _ensure_css() -> None:
    global _css_installed
    from .advanced_config_widgets import ensure_shared_css

    ensure_shared_css()
    display = Gdk.Display.get_default()
    if _css_installed or display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_CSS.encode("utf-8"))
    Gtk.StyleContext.add_provider_for_display(
        display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
    )
    _css_installed = True


def _answer_key(host: str, user: Optional[str] = None, port: Optional[int] = None) -> tuple:
    """What an answer OpenSSH gave is kept under: everything on the command
    line that can change it (``-l``, ``-p`` and the host). Every lookup,
    prefetch and readiness check builds its key here."""
    return (host, user, port)


def icon_or_label(icon: str, label: str, narrow: list) -> Gtk.Widget:
    """A button's child: *label*, or only *icon* in a narrow window (the
    pair is added to *narrow*, whose breakpoint swaps them)."""
    box = Gtk.Box(spacing=6)
    image = Gtk.Image.new_from_icon_name(icon)
    image.set_visible(False)
    text = Gtk.Label(label=label, use_underline=True)
    box.append(image)
    box.append(text)
    narrow.append((image, text))
    return box


def split_target(text: str) -> tuple:
    """``(user, host)`` of ``[user@]host[:port]``; the user is None when
    absent. See :func:`sshtune.core.target.parse_target` for the port."""
    target = parse_target(text)
    return target.user, target.host


class AdvancedConfigBase:
    """The editor, whatever shows it.

    The controller and its widgets, without a place on screen of their own:
    :class:`AdvancedConfigWindow` shows it as a window (sshtune's only
    host). What a host provides is the ``_host_*`` methods; ``embedded``
    stays for a host that shows the list of blocks itself.

    *client* is the backend; *on_saved* runs after each save.
    """

    #: True when shown inside another window: no title buttons, and the
    #: list of blocks is shown by the host, not beside the views.
    embedded = False

    def __init__(
        self,
        parent: Optional[Gtk.Window],
        client,
        *,
        on_saved: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__()
        _ensure_css()
        self._client = client
        #: The window this one was opened from: its client bridge carries
        #: the prompts of a connection test.
        self._parent_window = parent
        self._on_saved = on_saved
        self._saved_listeners: list = []
        self._closed_listeners: list = []
        self._told_closed = False
        #: The file on screen, as the backend names it ("" is the root), and
        #: every file of the configuration (the root first).
        self._file = ""
        self._files: tuple = ()
        #: The line map of the text as loaded: a line number of the saved
        #: file finds its block through it however the draft has changed.
        self._loaded_lines = LineMap({}, {})
        #: Where :meth:`go_to` was asked to go, until the file is on screen.
        self._pending_target: Optional[dict] = None
        self._pending_block = None
        #: Answers had for the draft as it is: see :meth:`_answer_cache`.
        self._answers: dict = {}
        self._answers_key: Optional[tuple] = None
        self._ask_lock = threading.Lock()
        self._prefetching = False
        self._prefetch_source = 0
        #: True while a move of the Raw view's cursor is selecting a block.
        self._selecting_from_raw = False
        #: A host kept in question: the one OpenSSH is asked about, whichever
        #: block the window selects. Empty: the selected block's own.
        self._pinned_host = ""
        #: Whether the user chose the host kept in question (typed it): then
        #: nothing but the user changes it, not a block picked, the search,
        #: a source followed, Back or another file (#18). A host the window
        #: put there itself gives way to the next block picked.
        self._pin_explicit = False
        #: The host to check was put there by the search (an exact name).
        self._check_from_search = False
        self._host_setup(parent)

        self.editor = DraftEditor()
        self._revision = ""
        self._display_name = ""
        self._writable = True
        self._loaded = False
        #: The last answer and the draft (line map, serial) it was about.
        self._evaluation: Optional[SshConfigDraftEvaluation] = None
        #: In place of an evaluation while the block picked names no host
        #: of its own: ``(header lines of the related blocks, the hosts of
        #: the configuration it applies to, the line map)``.
        self._related: Optional[tuple] = None
        self._evaluated_lines = LineMap({}, {})
        self._evaluated_serial = 0
        self._request_serial = 0
        self._evaluate_source = 0
        self._history_source = 0
        #: Bumped when trust in the configuration's commands changes: the
        #: answers had before it are of another question.
        self._trust_serial = 0
        #: Whether the evaluation scheduled next may run the configuration's
        #: trusted Match exec commands: only one the user asked for (a host
        #: typed, a block picked, Run). Edits, the search, prefetch, pattern
        #: samples, opening and saving never run them (#16).
        self._evaluate_execute = False
        #: The dialog a save is waiting on, if any.
        self._save_alert = None
        self.selected_uid: Optional[int] = None
        #: Where the selected block stood: a draft read anew (Apply, Reload)
        #: selects the block at the same place.
        self._selected_index = 0
        self._saving = False
        self._closing = False
        #: Places left by following a link (see _remember), and places
        #: gone back from.
        self._back: List[dict] = []
        self._forward: List[dict] = []
        self._jump_toast: Optional[Adw.Toast] = None

        self._build()
        keys = Gtk.ShortcutController()
        keys.set_scope(Gtk.ShortcutScope.LOCAL)
        for trigger, delta in (("<Alt>Up", -1), ("<Alt>Down", 1)):
            keys.add_shortcut(Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(trigger),
                Gtk.CallbackAction.new(lambda *_a, d=delta: self.move_selected(d)),
            ))
        self.add_controller(keys)
        # Back and forward through the places links jumped to: taken on the
        # way down, as undo is, so the Raw view's text view (which moves its
        # cursor with Alt+arrows) does not take them first.
        jump_keys = Gtk.ShortcutController()
        jump_keys.set_scope(Gtk.ShortcutScope.LOCAL)
        jump_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        for trigger, step in (("<Alt>Left", self.go_back), ("<Alt>Right", self.go_forward)):
            jump_keys.add_shortcut(Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(trigger),
                Gtk.CallbackAction.new(lambda *_a, s=step: s()),
            ))
        self.add_controller(jump_keys)
        # Undo and redo are the window's, wherever the keyboard is: a field
        # has an undo of its own for what was typed into it, which knows
        # nothing of a block deleted or moved, and would answer Ctrl+Z
        # first. So the keys are taken on the way down, before any field
        # sees them. (The Raw view keeps its own: text typed there is not
        # in the draft until it is applied.)
        history_keys = Gtk.ShortcutController()
        history_keys.set_scope(Gtk.ShortcutScope.LOCAL)
        history_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        for trigger, step in (
            ("<Control>z", self.undo), ("<Meta>z", self.undo),
            ("<Control><Shift>z", self.redo), ("<Meta><Shift>z", self.redo),
            ("<Control>y", self.redo),
        ):
            history_keys.add_shortcut(Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(trigger),
                Gtk.CallbackAction.new(lambda *_a, s=step: self._history_key(s)),
            ))
        self.add_controller(history_keys)
        # Ctrl+S saves from anywhere in the window, the Raw view's text
        # included: typed text is applied first (see save).
        save_keys = Gtk.ShortcutController()
        save_keys.set_scope(Gtk.ShortcutScope.LOCAL)
        save_keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        for trigger in ("<Control>s", "<Meta>s"):
            save_keys.add_shortcut(Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(trigger),
                Gtk.CallbackAction.new(lambda *_a: (self.save(), True)[1]),
            ))
        self.add_controller(save_keys)
        self._load()

    # ------------------------------------------------------------------
    # construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        self._toasts = Adw.ToastOverlay()
        self._host_set_content(self._toasts)
        view = Adw.ToolbarView()
        self._toasts.set_child(view)

        self.structured = StructuredView(self)
        self.effective = EffectiveView(self)
        self.raw = RawView(self)
        self.stack = Adw.ViewStack()
        self.stack.set_vexpand(True)
        if self.stack.find_property("hhomogeneous") is not None:
            # As wide as the page shown, not the widest page (libadwaita
            # 1.7+; before, _MIN_WIDTH covers the widest page anyway).
            self.stack.set_property("hhomogeneous", False)
        for name, widget, title, icon in (
            ("structured", self.structured, _("Directives"), "sshtune-directives-symbolic"),
            ("effective", self.effective, _("Effective"), "sshtune-effective-symbolic"),
            ("raw", self.raw, _("Raw"), "sshtune-raw-symbolic"),
        ):
            self.stack.add_titled_with_icon(widget, name, title, icon)
        self.stack.connect("notify::visible-child-name", self._on_page_shown)

        header = Adw.HeaderBar()
        self.header = header
        self.switcher = Adw.ViewSwitcher(stack=self.stack)
        self.switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        header.set_title_widget(self.switcher)
        self.sidebar_button = Gtk.ToggleButton(
            icon_name="sidebar-show-symbolic", active=True,
            tooltip_text=_("Toggle Sidebar"),
        )
        # Embedded, the list of blocks is in the host's sidebar.
        self.sidebar_button.set_visible(not self.embedded)
        header.pack_start(self.sidebar_button)
        # The keys are named beside the words: the buttons are small, and
        # an undo nobody finds is no undo.
        self.undo_button = Gtk.Button(
            icon_name="edit-undo-symbolic", tooltip_text=_("Undo") + " (Ctrl+Z)"
        )
        self.undo_button.connect("clicked", lambda *_a: self.undo())
        self.redo_button = Gtk.Button(
            icon_name="edit-redo-symbolic", tooltip_text=_("Redo") + " (Ctrl+Shift+Z)"
        )
        self.redo_button.connect("clicked", lambda *_a: self.redo())
        header.pack_start(self.undo_button)
        header.pack_start(self.redo_button)
        #: (icon, label) pairs of header buttons that show only their icon
        #: in a narrow window.
        self._narrow_icons: list = []
        # The host's own end of the bar (the app's main menu): first, so it
        # stands at the far end.
        self._host_header_end(header)
        self.save_button = Gtk.Button(
            child=icon_or_label("document-save-symbolic", _("Save"), self._narrow_icons),
            tooltip_text=_("Save") + " (Ctrl+S)",
        )
        self.save_button.add_css_class("suggested-action")
        self.save_button.connect("clicked", lambda *_a: self.save())
        header.pack_end(self.save_button)
        self.reload_button = Gtk.Button(
            icon_name="view-refresh-symbolic", tooltip_text=_("Reload from Disk")
        )
        self.reload_button.connect("clicked", self._on_reload)
        header.pack_end(self.reload_button)
        self._build_problems_button(header)
        if self.embedded:
            # No bar of its own under the main window's: the host shows
            # :attr:`header_widget` in its title row while the view is up.
            self.header_widget = self._embedded_header(header)
        else:
            self.header_widget = None
            view.add_top_bar(header)

        # Two banners, so that one never hides the other: what happened to
        # the file (read-only, changed on disk, could not be saved), and
        # what OpenSSH says about the draft.
        self.file_banner = Adw.Banner()
        self.file_banner.connect("button-clicked", self._on_file_banner_button)
        self._file_banner_action: Optional[Callable[[], None]] = None
        view.add_top_bar(self.file_banner)
        self.banner = Adw.Banner()
        # As text: it shows commands and OpenSSH's own words, which are
        # not markup and may well look like it.
        self.banner.set_use_markup(False)
        self.banner.connect("button-clicked", self._on_answer_banner_button)
        self._answer_banner_action: Optional[Callable[[], None]] = None
        view.add_top_bar(self.banner)
        # The block's title card heads the views' column (not the list of
        # blocks beside it).
        self.content_column = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.content_column.append(self._build_context_bar())
        self.content_column.append(self.stack)

        self.switcher_bar = Adw.ViewSwitcherBar(stack=self.stack)
        view.add_bottom_bar(self.switcher_bar)

        self.sidebar = BlockSidebar(self)
        self.target_entry = self.sidebar.target_entry
        #: The list of blocks: what a host puts in a sidebar of its own.
        self.sidebar_column = self.sidebar
        if self.embedded:
            view.set_content(self.content_column)
            self.split = None
        else:
            self.split = Adw.OverlaySplitView()
            self.split.set_sidebar(self.sidebar)
            self.split.set_content(self.content_column)
            self.split.set_min_sidebar_width(220)
            self.split.set_max_sidebar_width(300)
            self.split.bind_property(
                "show-sidebar", self.sidebar_button, "active",
                GObject.BindingFlags.BIDIRECTIONAL | GObject.BindingFlags.SYNC_CREATE,
            )
            view.set_content(self.split)

        self.set_size_request(*self._host_min_size())
        narrow = Adw.Breakpoint.new(
            Adw.BreakpointCondition.parse(f"max-width: {_NARROW_BELOW}px")
        )
        narrow.add_setter(self.switcher, "visible", False)
        narrow.add_setter(self.switcher_bar, "reveal", True)
        if self.split is not None:
            narrow.add_setter(self.split, "collapsed", True)
        for image, label in self._narrow_icons:
            narrow.add_setter(image, "visible", True)
            narrow.add_setter(label, "visible", False)
        narrow.add_setter(self.problems_label, "visible", False)
        narrow.add_setter(self.problems_count, "visible", True)
        narrow.connect("apply", lambda *_a: self.effective.set_compact(True))
        narrow.connect("unapply", lambda *_a: self.effective.set_compact(False))
        self.add_breakpoint(narrow)

    def _embedded_header(self, header: Adw.HeaderBar) -> Gtk.Widget:
        """The header's controls as one row for the host's title bar:
        undo and redo, the view switcher centred, Reload and Save."""
        for widget in (self.sidebar_button, self.undo_button, self.redo_button,
                       self.save_button, self.reload_button):
            header.remove(widget)
        header.set_title_widget(None)
        start = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        for button in (self.undo_button, self.redo_button):
            button.add_css_class("flat")
            start.append(button)
        end = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self.reload_button.add_css_class("flat")
        end.append(self.reload_button)
        end.append(self.save_button)
        row = Gtk.CenterBox(start_widget=start, center_widget=self.switcher, end_widget=end)
        row.set_valign(Gtk.Align.CENTER)
        row.set_margin_start(6)
        row.set_margin_end(6)
        return row

    def _build_context_bar(self) -> Gtk.Widget:
        """The block on screen: its title card (see the Directives view),
        above all three views, so it is named once whichever is shown."""
        bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        bar.add_css_class("advcfg-context")
        bar.append(self._build_pin_bar())
        bar.append(self.structured.block_group)
        return bar

    def _build_pin_bar(self) -> Gtk.Widget:
        """Says which host is kept in question while the user pinned one,
        whichever page is shown, with the way back to following blocks."""
        box = Gtk.Box(spacing=8, margin_start=12, margin_end=12, margin_top=6)
        box.append(Gtk.Image.new_from_icon_name("computer-symbolic"))
        self.pin_label = Gtk.Label(xalign=0, hexpand=True, ellipsize=Pango.EllipsizeMode.END)
        box.append(self.pin_label)
        unpin = Gtk.Button(label=_("Unpin"), valign=Gtk.Align.CENTER)
        unpin.add_css_class("flat")
        unpin.set_tooltip_text(_("Check the selected block's own host again"))
        unpin.connect("clicked", lambda *_a: self.unpin())
        box.append(unpin)
        self.pin_bar = Gtk.Revealer(child=box, reveal_child=False)
        return self.pin_bar

    def _show_pin(self) -> None:
        pinned = self._pin_explicit and bool(self._pinned_host)
        if pinned:
            self.pin_label.set_label(messages.pinned_host_text(self._pinned_host))
            self.pin_label.set_tooltip_text(self.pin_label.get_label())
        self.pin_bar.set_reveal_child(pinned)
        self.effective.set_pinned(pinned)

    def unpin(self) -> None:
        """Stop keeping the host the user chose: the selected block says
        which host is checked again."""
        if not self._pinned_host:
            return
        self._check_from_search = False
        self._set_typed("")
        self._target_changed(idle=not self._answer_ready(), execute=True)

    # ------------------------------------------------------------------
    # convenience for callers and tests
    # ------------------------------------------------------------------

    @property
    def draft(self):
        return self.editor.draft

    @property
    def raw_pending(self) -> bool:
        return self.raw.pending

    @property
    def dirty(self) -> bool:
        return self.editor.dirty or self.raw.pending

    def target_text(self) -> str:
        """The host OpenSSH is asked about: the one kept in question, else
        the one the selected block names. Empty: none."""
        return self._typed_host() or first_host_name(
            self.editor.find_block(self.selected_uid)
        )

    def _typed_host(self) -> str:
        """The host asked about whichever block is selected, if there is
        one a caller asked to keep in question (``go_to`` with *pin*, a
        source followed, a host name searched for).
        Empty otherwise: the selected block then says."""
        return self._pinned_host

    def show_page(self, name: str) -> None:
        """Make one of the three views the one on screen."""
        if name in PAGES and self.stack.get_visible_child_name() != name:
            self.stack.set_visible_child_name(name)

    def check_host(self, text: str) -> None:
        """A host typed in Effective's field: OpenSSH is asked about it,
        whichever block is selected, until a block is picked. Cleared: the
        selected block's own host again."""
        self._check_from_search = False
        if text.strip() == self._pinned_host:
            if text.strip() and not self._pin_explicit:
                self._set_typed(text, explicit=True)   # now the user's choice
            return
        self._set_typed(text, explicit=True)
        self._target_changed(execute=True)

    # -- the search field ------------------------------------------------

    def search_changed(self) -> None:
        """The sidebar's search: keep the blocks found, and select the one
        the search is most likely about (the one that names the host typed,
        else the first found)."""
        self.sidebar.refilter()
        words = self.sidebar.search_words()
        typed = self.target_entry.get_text().strip()
        # The exact name of a host the configuration names is the host
        # checked: the second name of "Host a b" shows what OpenSSH
        # resolves for b, not for a. Anything else typed is a search only,
        # and a host the search put there goes with it.
        named = typed if typed in plain_host_names(self.editor.blocks) else ""
        if self._pin_explicit:
            named = ""                  # a host the user pinned stays
        elif named or self._check_from_search:
            self._check_from_search = bool(named)
            if named != self._pinned_host:
                self._set_typed(named)
                self._target_changed()
        if not words:
            return
        found = [block for block in self.editor.blocks if block_matches(block, words)]
        if not found:
            return
        best = next(
            (block for block in found
             if block.kind == HOST and typed in block.patterns.split()),
            found[0],
        )
        if self.editor.find_block(self.selected_uid) in found and best is found[0]:
            return                      # what is selected is among the found
        self.select_block(best.uid)

    # -- the host being checked -------------------------------------------

    def _set_typed(self, text: str, *, explicit: bool = False) -> None:
        """Keep a host in question whichever block the window selects (a
        source followed, a host name searched for, ``go_to`` with *pin*);
        "" hands the question back to the selected block. *explicit*: the
        user chose it (see ``_pin_explicit``)."""
        self._pinned_host = text.strip()
        self._pin_explicit = explicit and bool(self._pinned_host)
        if hasattr(self, "pin_bar"):
            self._show_pin()

    # ------------------------------------------------------------------
    # background work
    # ------------------------------------------------------------------

    def _run(self, work: Callable[[], object],
             done: Callable[[object, Optional[BaseException]], None]) -> None:
        def worker():
            try:
                result, error = work(), None
            except BaseException as exc:  # noqa: BLE001 - reported to the UI
                result, error = None, exc
            GLib.idle_add(lambda: (None if self._closing else done(result, error), False)[1])

        threading.Thread(target=worker, daemon=True, name="sshtune-editor").start()

    # ------------------------------------------------------------------
    # loading and saving (through the backend)
    # ------------------------------------------------------------------

    def _load(self, file: Optional[str] = None) -> None:
        """Load a file of the configuration: the one on screen again, or
        *file* as the backend named it ("" is the root)."""
        wanted = self._file if file is None else file
        self.save_button.set_sensitive(False)
        self._run(
            (lambda: self._client.get_ssh_config_text(wanted)) if wanted
            else self._client.get_ssh_config_text,
            self._on_loaded,
        )

    def _on_loaded(self, result, error) -> None:
        if error is not None:
            logger.debug("Advanced Configuration could not load", exc_info=error)
            self._show_file_banner(_("The SSH configuration could not be read."))
            self._pending_target = None
            self._sync_files()
            return
        same_file = self._loaded and str(getattr(result, "file", "") or "") == self._file
        self._file = str(getattr(result, "file", "") or "")
        self._files = tuple(getattr(result, "files", ()) or ())
        self._revision = result.revision
        self._display_name = result.display_name
        self._writable = bool(result.writable)
        self.editor.load(result.text)
        self._forget_answers()      # another text, whatever its serial says
        self._loaded_lines = self.editor.lines
        self._loaded = True
        self.raw.discard()
        if not same_file:
            self._selected_index = self._first_index()
        self.selected_uid = None            # the blocks are new: chosen again
        self._show_file_banner(
            "" if self._writable
            else _("This SSH configuration is read-only: changes cannot be saved.")
        )
        self._show_draft(evaluate_now=True)
        self._check_at_open()
        self._apply_pending_target()
        self._apply_pending_block()
        self._watch_files()

    # -- files changed on disk ------------------------------------------------

    def _watch_files(self) -> None:
        """Watch the configuration as a whole: every file it reads, and the
        folders its Include lines look in (a new file matching a wildcard
        is a change too, #17). Another editor or a dotfiles tool may change
        any of it while it is open here. Rebuilt whenever the configuration
        is read again: its Include lines may have changed."""
        for monitor in getattr(self, "_monitors", ()):
            monitor.cancel()
        self._monitors = []
        self._disk_source = getattr(self, "_disk_source", 0)
        store = getattr(self._client, "store", None)
        paths = store.watch_paths() if store is not None else []
        for path in paths:
            try:
                where = Gio.File.new_for_path(str(path))
                if path.is_dir():
                    monitor = where.monitor_directory(Gio.FileMonitorFlags.WATCH_MOVES, None)
                else:
                    monitor = where.monitor_file(Gio.FileMonitorFlags.WATCH_MOVES, None)
            except GLib.Error:
                continue
            monitor.connect("changed", self._on_disk_event)
            self._monitors.append(monitor)

    def _on_disk_event(self, *_args) -> None:
        if self._disk_source:
            GLib.source_remove(self._disk_source)
        self._disk_source = GLib.timeout_add(500, self._check_disk)

    def _check_disk(self) -> bool:
        """Whether the configuration on disk is still the one loaded: its
        revision says, so this window's own saves are no news."""
        self._disk_source = 0
        store = getattr(self._client, "store", None)
        if store is None or not self._loaded or self._saving:
            return False
        loaded = self._revision

        def done(revision, error) -> None:
            if error is None and loaded == self._revision and not self._saving:
                self._watch_files()  # a folder created, an Include added
            if error is not None or revision == self._revision or loaded != self._revision:
                return              # unreadable now, unchanged, or reloaded meanwhile
            if self._saving:
                return
            if self.dirty or self.raw.pending:
                self._show_file_banner(
                    _("The SSH configuration changed on disk since it was opened."),
                    _("Reload"), self._on_reload,
                )
                # The draft stays, but what it is read with changed: the
                # files it reads, and every answer had.
                self._refresh_files()
                self._forget_answers()
                self._schedule_evaluation(now=True)
                return
            self._load()
            self._toasts.add_toast(Adw.Toast.new(_("Reloaded: the file changed on disk")))

        self._run(lambda: store.revision() or "empty", done)
        return False

    def _first_index(self) -> int:
        """The block selected when a file opens: its first Host or Match
        block (the global options say little on their own), else its first
        block."""
        for index, block in enumerate(self.editor.blocks):
            if block.kind != GLOBAL:
                return index
        return 0

    def _check_at_open(self) -> None:
        """Ask OpenSSH about the file as it is, before any host is looked
        at: a configuration OpenSSH already rejects is said so at once."""
        serial = self.editor.serial
        try:
            request = EvaluateSshConfigDraftRequest(
                text=self.editor.text, host=_CHECK_HOST, file=self._file
            )
        except (TypeError, ValueError):
            return

        def done(result, error) -> None:
            if error is not None or result is None:
                return
            if result.errors and serial == self.editor.serial and self._evaluation is None:
                self._show_answer_banner(messages.error_text(result.errors[0]))

        self._run(lambda: self._ask_once(request), done)

    def save(self) -> None:
        """Save what is on screen, after asking OpenSSH whether it accepts it."""
        if self._saving or not self.dirty or not self._writable:
            return
        if self.raw.pending:
            # The other views wait while text is being typed, so the text
            # is the newer of the two: it is what gets saved.
            self.apply_raw()
            if not self.dirty:
                return
        self._saving = True
        self._update_chrome()
        # The text, the file it is of and the revision it was loaded at are
        # taken together, now: the save is of this document, whatever is on
        # screen by the time OpenSSH has been asked.
        text, file, revision = self.editor.text, self._file, self._revision
        # Files the lines name, as they are now (with the text they go with).
        problems = self._file_problems()
        try:
            request = EvaluateSshConfigDraftRequest(text=text, host=_CHECK_HOST, file=file)
        except (TypeError, ValueError):
            self._refuse_unchecked()
            return
        self._check_then_save(request, text, file, revision, problems, execute=False)

    def _check_then_save(
        self, request, text: str, file: str, revision: str, problems: list, *, execute: bool
    ) -> None:
        """Ask OpenSSH about *text*, then save it or say why not. Saving
        runs none of the configuration's commands on its own (#15, #16):
        when the check needs them, the user chooses (Run and Check, or Save
        Unchecked, told what was not checked)."""

        def then_save() -> None:
            if problems:
                self._confirm_problems(text, file, revision, problems)
            else:
                self._write(text, file, revision)

        def checked(result, error) -> None:
            if error is not None or result is None:
                # Not knowing is no yes: nothing is written unchecked.
                logger.debug("the save check could not ask OpenSSH", exc_info=error)
                self._refuse_unchecked()
            elif result.errors:
                self._refuse_rejected(result.errors[0])
            elif result.pending_exec or result.blocked_exec:
                self._confirm_unchecked(
                    result, then_save,
                    lambda: self._check_then_save(
                        request, text, file, revision, problems, execute=True
                    ),
                )
            else:
                then_save()

        self._run(lambda: self._ask_once(request, execute=execute), checked)

    def _confirm_unchecked(self, result, save, run_and_check) -> None:
        """OpenSSH could not check the configuration without running its
        commands. Say so, and save only if asked to."""
        untrusted = bool(result.pending_exec)
        alert = Adw.AlertDialog(
            heading=_("Save Without OpenSSH's Check?"),
            body=messages.unchecked_save_text(result),
        )
        alert.add_response("cancel", _("Cancel"))
        alert.add_response("save", _("Save Unchecked"))
        alert.set_response_appearance("save", Adw.ResponseAppearance.DESTRUCTIVE)
        if not untrusted:
            alert.add_response("run", _("Run and Check"))
            alert.set_response_appearance("run", Adw.ResponseAppearance.SUGGESTED)
        alert.set_default_response("cancel")
        alert.set_close_response("cancel")

        def answered(_dialog, response: str) -> None:
            self._save_alert = None
            if response == "save":
                save()
            elif response == "run":
                run_and_check()
            else:
                self._save_over()

        alert.connect("response", answered)
        self._save_alert = alert
        alert.present(self)

    def _refuse_unchecked(self) -> None:
        self._toasts.add_toast(Adw.Toast.new(_(
            "Not saved: OpenSSH could not be asked to check the configuration."
        )))
        self._save_over()

    def _refuse_rejected(self, error) -> None:
        """OpenSSH refuses the whole file over one such line, so it is not
        saved: say which line, and offer to show it."""
        alert = Adw.AlertDialog(
            heading=_("Not Saved: OpenSSH Rejects This Configuration"),
            body=messages.error_text(error) + "\n\n" + _(
                "OpenSSH refuses the whole configuration over one such line, so no "
                "SSH connection would start. Correct it, then save."
            ),
        )
        alert.add_response("cancel", _("Close"))
        if error.line:
            alert.add_response("show", _("Show Line"))
            alert.set_response_appearance("show", Adw.ResponseAppearance.SUGGESTED)
            alert.set_default_response("show")
        alert.set_close_response("cancel")

        def answered(_dialog, response: str) -> None:
            self._save_alert = None
            self._save_over()
            if response == "show":
                if error.file:
                    self.reveal_source(error.file, error.line)
                else:
                    self._reveal_draft_line(error.line)

        alert.connect("response", answered)
        self._save_alert = alert
        alert.present(self)

    def _reveal_draft_line(self, line: int) -> None:
        """Show line *line* of the text on screen."""
        uid = self.editor.owner_of_line(line, self.editor.lines)
        if uid is None:
            return
        owner, _option = self.editor.find_option(uid)
        self.show_page("structured")
        self.select_block(owner.uid if owner is not None else uid)
        GLib.idle_add(lambda: (self.structured.reveal(uid), False)[1])

    def _file_problems(self) -> list:
        """Key and certificate files the enabled blocks name that OpenSSH
        will not use: missing, or (a private key) readable by others. Not
        reasons to refuse a save, as a rejected line is: OpenSSH only skips
        the file, and the other connections are untouched."""
        found = []
        for block in self.editor.blocks:
            if block.disabled:
                continue
            for option in block.options:
                keyword = option.keyword.lower()
                if keyword not in ("identityfile", "certificatefile"):
                    continue
                status = fields.key_file_status(option.value)
                if status.state == fields.KEY_MISSING or (
                    keyword == "identityfile" and status.state == fields.KEY_OPEN
                ):
                    found.append(messages.value_problem_text(
                        fields.home_relative(status.path),
                        messages.key_status_text(status.state, status.mode),
                    ))
        return found

    def _confirm_problems(self, text: str, file: str, revision: str, problems: list) -> None:
        alert = Adw.AlertDialog(
            heading=_("Save With Problems?"),
            body=_("OpenSSH accepts this configuration, but will not use these files:")
            + "\n" + "\n".join(f"• {problem}" for problem in problems),
        )
        alert.add_response("cancel", _("Cancel"))
        alert.add_response("save", _("Save Anyway"))
        alert.set_default_response("cancel")
        alert.set_close_response("cancel")

        def answered(_dialog, response: str) -> None:
            self._save_alert = None
            if response == "save":
                self._write(text, file, revision)
            else:
                self._save_over()

        alert.connect("response", answered)
        self._save_alert = alert
        alert.present(self)

    def _write(self, text: str, file: str, revision: str) -> None:
        if file != self._file or revision != self._revision:
            # Not the document on screen any more: its text is not written
            # over another file, nor at another revision.
            self._save_over()
            return
        request = SaveSshConfigTextRequest(text=text, expected_revision=revision, file=file)
        self._run(
            lambda: self._client.save_ssh_config_text(request),
            lambda result, error: self._on_saved_result(text, result, error),
        )

    def restore_version(self, text: str) -> None:
        """Put an earlier version of the file on screen as a draft: nothing
        is written until it is saved (which keeps the version it replaces).
        Undo brings back what was there."""
        if self._saving or not self._loaded or text == self.editor.text:
            return
        if self.raw.pending:
            self.raw.discard()
        self.editor.replace_text(text)
        self._after_structure()
        self._toasts.add_toast(Adw.Toast.new(_("Earlier version restored. Save to keep it.")))

    def _save_over(self) -> None:
        """A save has ended, written or not: what waited for it goes on."""
        self._saving = False
        self._update_chrome()
        self._sync_files()
        self._apply_pending_target()

    def _on_saved_result(self, text: str, result, error) -> None:
        self._saving = False
        if error is not None:
            self._pending_target = None
            code = error.code if isinstance(error, SshtuneError) else None
            if code is ErrorCode.STALE_EDITOR:
                self._show_file_banner(
                    _("The SSH configuration changed on disk since it was opened."),
                    # Through the menu's Reload: it asks before dropping the
                    # draft this save was meant to keep.
                    _("Reload"), self._on_reload,
                )
            elif code is ErrorCode.BACKUP_FAILED:
                self._show_file_banner(
                    _("Not saved: the previous version could not be kept as a backup, "
                      "so the file was left as it was."),
                    _("Dismiss"), lambda: None,
                )
            elif code is ErrorCode.SSH_CONFIG_READ_ONLY:
                self._writable = False
                self._show_file_banner(
                    _("This SSH configuration is read-only: changes cannot be saved.")
                )
            else:
                logger.debug("Advanced Configuration could not save", exc_info=error)
                self._show_file_banner(
                    _("The SSH configuration could not be saved."), _("Dismiss"), lambda: None,
                )
            self._update_chrome()
            return
        self._revision = result.revision
        self.editor.mark_saved(text)
        self._watch_files()                  # its Include lines may have changed
        self._show_file_banner("")          # an earlier failure is history
        self._toasts.add_toast(Adw.Toast.new(_("SSH configuration saved")))
        self._update_chrome()
        self._sync_files()
        self._apply_pending_target()         # a place asked for during the save
        self._schedule_evaluation(now=True)  # Match exec commands are saved now
        for listener in [self._on_saved, *self._saved_listeners]:
            if not callable(listener):
                continue
            try:
                listener()
            except Exception:
                logger.debug("on_saved failed", exc_info=True)

    def _on_reload(self, *_args) -> None:
        if self._saving:
            return                  # the save is of the text on screen
        if self.dirty:
            self._confirm_discard(lambda: self._load())
        else:
            self._load()

    # ------------------------------------------------------------------
    # the files of the configuration
    # ------------------------------------------------------------------

    def _refresh_files(self) -> None:
        """The configuration's files as they are now, the draft kept."""
        store = getattr(self._client, "store", None)
        if store is None:
            return
        try:
            self._files = store.file_refs()
        except Exception:               # unreadable now: the list stays
            logger.debug("the file list could not be read again", exc_info=True)
            return
        self._sync_files()

    def _sync_files(self) -> None:
        """Show which file is on screen, in the sidebar and the Raw view."""
        self.sidebar.sync(self.editor.blocks, self._files, self._file, self._display_name)
        self.sidebar.select(self.selected_uid)
        self.raw.set_files(self._files, self._file)
        self.structured.set_file_name(self._display_name)

    def open_file(self, file: str) -> None:
        """Put another file of the configuration on screen: *file* as the
        backend named it ("" is the root). Unsaved changes are asked about
        first; keeping them leaves the file on screen where it is."""
        if file == self._file:
            return
        if self._saving:
            # Not while a save is under way: it is of the file on screen. A
            # place asked for (go_to) is gone to when the save is over.
            self._sync_files()
            return

        def stay() -> None:
            self._pending_target = None
            self._sync_files()

        if self.dirty:
            self._confirm_discard(lambda: self._load(file), stay)
        else:
            self._load(file)

    def _file_named(self, source: str) -> str:
        """The backend's name for *source*, a path as a connection reports
        its source file. The root, and a path the configuration does not
        read, are the root (""): there is nowhere else to look."""
        for ref in self._files[1:]:
            if ref.file == source:
                return ref.file
        return ""

    # ------------------------------------------------------------------
    # going to a place (the entry point for the rest of the app)
    # ------------------------------------------------------------------

    def add_saved_listener(self, callback: Callable[[], None]) -> None:
        """Run *callback* after each save: for a caller that shows values
        the save may have changed."""
        self._saved_listeners.append(callback)

    def go_to(
        self,
        *,
        host: str = "",
        line: int = 0,
        option: str = "",
        file: str = "",
        pin: bool = False,
    ) -> None:
        """Show a place of the configuration. See
        ``docs/architecture/advanced-configuration-navigation.md``.

        May be called before the window has loaded: it goes there once the
        file is on screen.
        """
        self._pending_target = dict(
            host=str(host or "").strip(), line=int(line or 0),
            option=str(option or "").strip(), file=str(file or ""), pin=bool(pin),
        )
        if self._loaded:
            self._apply_pending_target()

    def start_block(self, patterns: str, options=()) -> None:
        """Begin a new Host block with this Host line and these options.

        What the connection editor hands over when a pattern is typed where
        a connection's name goes: the block is added to the draft, selected
        and left unsaved, for the user to place and complete. *options* is
        ``(keyword, value)`` pairs. May be called before the window has
        loaded: the block is added once the file is on screen.
        """
        self._pending_block = (
            str(patterns or "").strip(),
            tuple((str(key), str(value)) for key, value in options),
        )
        if self._loaded:
            self._apply_pending_block()

    def _apply_pending_block(self) -> None:
        pending = getattr(self, "_pending_block", None)
        if pending is None:
            return
        self._pending_block = None
        patterns, options = pending
        block = self.editor.add_block(HOST)
        if block is None:
            return
        self.editor.set_patterns(block.uid, patterns)
        # A new block starts with one empty option: the first one fills it.
        for index, (key, value) in enumerate(options):
            if index == 0 and block.options:
                self.editor.set_option(block.options[0].uid, "key", key)
                self.editor.set_option(block.options[0].uid, "value", value)
            else:
                self.editor.add_option(block.uid, key, value)
        self.selected_uid = block.uid
        self.show_page("structured")
        self._after_structure()
        GLib.idle_add(lambda: (self.structured.focus_patterns(), False)[1])

    def _apply_pending_target(self) -> None:
        target = self._pending_target
        if target is None:
            return
        wanted = self._file_named(target["file"])
        if wanted != self._file:
            self.open_file(wanted)          # comes back here once it has loaded
            return
        self._pending_target = None
        host, line, option = target["host"], target["line"], target["option"]
        if target["pin"] and host and not self._pin_explicit:
            self._set_typed(host)
            self._target_changed(execute=True)
        uid = self.editor.owner_of_line(line, self._loaded_lines) if line else None
        if uid is None and host:
            uid = self._block_declaring(host)
        if uid is None:
            if line:
                # No block owns the line (a comment, a line OpenSSH cannot
                # place): it is shown as text.
                self.show_page("raw")
                self.raw.show_line(line)
            elif host:
                self._toasts.add_toast(Adw.Toast.new(
                    _("No Host block names “{host}” in this file.").format(host=host)
                ))
            return
        owner, _found = self.editor.find_option(uid)
        block = owner if owner is not None else self.editor.find_block(uid)
        if block is None:
            return
        if option:
            wanted_key = option.lower()
            uid = next(
                (item.uid for item in block.options if item.keyword == wanted_key),
                uid,
            )
        if self.stack.get_visible_child_name() == "raw":
            self.show_page("structured")
        self.select_block(block.uid)

        def show() -> bool:
            # Once laid out: a window just opened has no sizes yet.
            if self.selected_uid == block.uid:
                self.structured.reveal(uid)
            return False

        GLib.timeout_add(150, show)

    def _block_declaring(self, host: str) -> Optional[int]:
        for block in self.editor.blocks:
            if block.kind == HOST and not block.disabled and host in declared_hosts(
                block.patterns.split()
            ):
                return block.uid
        return None

    def _confirm_discard(
        self, proceed: Callable[[], None], stay: Optional[Callable[[], None]] = None
    ) -> None:
        alert = Adw.AlertDialog(
            heading=_("Discard unsaved changes?"),
            body=_("The changes made here have not been saved to the SSH configuration."),
        )
        alert.add_response("cancel", _("Cancel"))
        alert.add_response("discard", _("Discard"))
        alert.set_response_appearance("discard", Adw.ResponseAppearance.DESTRUCTIVE)
        alert.set_default_response("cancel")
        alert.set_close_response("cancel")
        alert.connect(
            "response",
            lambda _d, r: proceed() if r == "discard" else (stay() if stay else None),
        )
        alert.present(self)

    def add_closed_listener(self, callback: Callable[[], None]) -> None:
        """Run *callback* when the window closes for good. (Not GTK's
        "destroy": that waits for the last reference to the window, and
        whoever wants to know that it closed is holding one.)"""
        self._closed_listeners.append(callback)

    def _tell_closed(self) -> None:
        first = not self._told_closed
        for monitor in getattr(self, "_monitors", ()):
            monitor.cancel()
        self._monitors = []
        self._closing = self._told_closed = True
        if first:
            for listener in self._closed_listeners:
                try:
                    listener()
                except Exception:
                    logger.debug("closed listener failed", exc_info=True)

    def _on_close_request(self, *_args) -> bool:
        """Whether closing has to wait: True while unsaved changes are
        asked about. Discarding closes through :meth:`_host_close`."""
        if self._closing or not self.dirty:
            self._tell_closed()
            return False

        def close():
            self._closing = True
            self._host_close()

        self._confirm_discard(close, self._host_close_refused)
        return True

    def _host_close_refused(self) -> None:
        """The user kept the unsaved changes: nothing closes."""

    def _host_dirty_changed(self) -> None:
        """The draft became unsaved, or saved: for a host that shows it."""

    # -- banners ------------------------------------------------------------

    def _show_file_banner(
        self, text: str, button: str = "", action: Optional[Callable[[], None]] = None
    ) -> None:
        self.file_banner.set_title(text)
        self.file_banner.set_button_label(button or None)
        self._file_banner_action = action
        self.file_banner.set_revealed(bool(text))

    def _on_file_banner_button(self, *_args) -> None:
        action, self._file_banner_action = self._file_banner_action, None
        self.file_banner.set_revealed(False)
        if callable(action):
            action()

    def _show_answer_banner(
        self, text: str, button: str = "", action: Optional[Callable[[], None]] = None
    ) -> None:
        self.banner.set_title(text)
        self.banner.set_button_label(button or None)
        self._answer_banner_action = action
        self.banner.set_revealed(bool(text))

    def _on_answer_banner_button(self, *_args) -> None:
        action = self._answer_banner_action
        if callable(action):
            action()

    # ------------------------------------------------------------------
    # showing the draft
    # ------------------------------------------------------------------

    def _show_draft(self, *, evaluate_now: bool = False) -> None:
        """Put the editor's draft on screen (in place) and ask about it."""
        blocks = self.editor.blocks
        if self.editor.find_block(self.selected_uid) is None:
            # The block selected is gone (deleted, or the draft read anew):
            # the one at its place is selected, so there always is one.
            self.selected_uid = None
            if blocks:
                index = min(max(self._selected_index, 0), len(blocks) - 1)
                self.selected_uid = blocks[index].uid
        block = self.editor.find_block(self.selected_uid)
        if block is not None:
            self._selected_index = blocks.index(block)
        self._sync_files()
        self.structured.show(block)
        self.raw.set_text(self.editor.text)
        self._mark_selection_in_raw(scroll=False)
        self._update_chrome()
        self._show_answer()                     # the last answer, until the new one
        self._schedule_evaluation(now=evaluate_now)

    def _update_chrome(self) -> None:
        busy = self._saving
        self.undo_button.set_sensitive(self.editor.can_undo and not busy)
        self.redo_button.set_sensitive(self.editor.can_redo and not busy)
        self.save_button.set_sensitive(self.dirty and self._writable and not busy)
        self._host_dirty_changed()
        # One editor at a time: while text typed in the Raw view waits to
        # be applied, the blocks are not edited beside it (the two would
        # overwrite each other).
        pending = self.raw.pending
        self.structured.set_sensitive(not pending)
        self.sidebar.list.set_sensitive(not pending)
        self.sidebar.new_button.set_sensitive(not pending)

    def _target_changed(self, *, idle: bool = False, execute: bool = False) -> None:
        # The field follows at once: the answer may be a while (a pattern
        # block's is asked of many hosts).
        self.effective.set_host(self.target_text(), self._typed_host())
        # A command can depend on the host (%h, %r): agreement to run it
        # was for the host in question at the time.
        self._schedule_evaluation(
            idle=idle, now=not idle and self._answer_ready(), execute=execute
        )

    def _toast_refusal(self, refusal) -> None:
        if refusal is Refusal.GLOBAL_ORDER:
            text = _(
                "Global options must stay above every Host and Match block: "
                "OpenSSH reads an option below a Host line as that host's."
            )
        elif refusal is Refusal.HOST_PATTERNS_UNCONVERTIBLE:
            text = _(
                "These host patterns contain quotes or commas, which a Match "
                "line reads differently. Change the line in the Raw view."
            )
        elif refusal is Refusal.MATCH_HOST_AFTER_HOSTNAME:
            text = _(
                "Match host checks the name after HostName has replaced it, "
                "which a Host block cannot do. Use Match originalhost to check "
                "the name as typed."
            )
        elif refusal is Refusal.MATCH_NOT_HOST_NAMES:
            text = _(
                "This Match block checks more than the host name, so it cannot "
                "become a Host block without applying to different connections."
            )
        elif refusal is Refusal.PATTERNS_CASE_SENSITIVE:
            text = _(
                "These host names contain capital letters. A Host line matches "
                "them exactly, but a Match line ignores case, so the block would "
                "apply to different connections. Change the line in the Raw view."
            )
        else:
            return
        self._toasts.add_toast(Adw.Toast.new(text))

    # ------------------------------------------------------------------
    # edits (called by the views and by keys)
    # ------------------------------------------------------------------

    def _after_structure(self, result=True) -> bool:
        """An edit that changed the draft's shape: redraw in place."""
        if isinstance(result, Refusal):
            self._toast_refusal(result)
            return False
        if not result:
            return False
        self._cancel_history_timer()
        self._show_draft(evaluate_now=True)
        return True

    def _after_typing(self, changed: bool) -> None:
        if not changed:
            return
        self.raw.set_text(self.editor.text)
        self._mark_selection_in_raw(scroll=False)
        # The sidebar names blocks by their patterns, user and address.
        self.sidebar.sync(self.editor.blocks, self._files, self._file, self._display_name)
        self._schedule_history()
        self._update_chrome()
        self._schedule_evaluation()

    def add_block(self, kind: str) -> None:
        block = self.editor.add_block(kind)
        if block is None:
            return
        self.selected_uid = block.uid
        self.show_page("structured")
        self._after_structure()
        GLib.idle_add(lambda: (self.structured.focus_patterns(), False)[1])

    def move_block(self, uid: int, index: int) -> bool:
        return self._after_structure(self.editor.move_block(uid, index))

    def move_block_by(self, uid: int, delta: int) -> bool:
        return self._after_structure(self.editor.move_block_by(uid, delta))

    def move_selected(self, delta: int) -> bool:
        """Alt+Up / Alt+Down: move the selected block one place."""
        if self.selected_uid is not None and not self.raw.pending:
            self.move_block_by(self.selected_uid, delta)
        return True

    def drop_block(self, uid: int, onto_uid: int, before: bool) -> bool:
        """A block dropped beside another in the sidebar."""
        blocks = self.editor.blocks
        source, target = self.editor.find_block(uid), self.editor.find_block(onto_uid)
        if source is None or target is None:
            return False
        index = blocks.index(target) + (0 if before else 1)
        if blocks.index(source) < index:
            index -= 1
        return self.move_block(uid, index)

    def set_block_kind(self, uid: int, kind: str) -> None:
        """Host to Match or back, for the same hosts."""
        if not self._after_structure(self.editor.set_kind(uid, kind)):
            self._show_draft()              # refused: the chooser goes back

    def toggle_block(self, uid: int) -> None:
        if not self._after_structure(self.editor.toggle_block(uid)):
            self._show_draft()              # refused: the switch goes back

    def duplicate_block(self, uid: int) -> None:
        copy = self.editor.duplicate_block(uid)
        if copy is not None:
            self.selected_uid = copy.uid
            self._after_structure()

    def delete_block(self, uid: int) -> None:
        self._after_structure(self.editor.delete_block(uid))

    def add_option(self, block_uid: int, key: str = "", value: str = "") -> None:
        """Add a line to a block, and focus it (its keyword when empty)."""
        option = self.editor.add_option(block_uid, key, value)
        if option is None:
            return
        self._after_structure()
        GLib.idle_add(lambda: (self.structured.focus_option(option.uid, key=not key), False)[1])

    def move_option(self, uid: int, index: int) -> None:
        """Put line *uid* at *index* of its block (as the list was before
        the move), with an undo step of its own."""
        block, option = self.editor.find_option(uid)
        if option is None:
            return
        self._after_structure(self.editor.move_option(uid, block.uid, index))

    # -- key files ---------------------------------------------------------------

    def browse_identity(self, uid: int) -> None:
        """Choose the file of a key (IdentityFile, CertificateFile) line.

        Gtk.FileDialog goes through the FileChooser portal when sandboxed.
        In the Flatpak a file outside ~/.ssh comes back as a portal path
        (/run/user/…/doc/…) the bundled OpenSSH cannot rely on, so it is
        mapped to its host path (M4, docs/architecture.md)."""
        from ..platform.paths import get_ssh_dir

        _block, option = self.editor.find_option(uid)
        if option is None:
            return
        kind = "cert" if option.keyword == "certificatefile" else "key"
        dialog = Gtk.FileDialog(title=_("Choose a Key File"))
        try:
            folder = get_ssh_dir()
            if os.path.isdir(folder):
                dialog.set_initial_folder(Gio.File.new_for_path(folder))
        except Exception:
            logger.debug("No SSH folder to start the key chooser in", exc_info=True)
        # The window the person is looking at (#1103): this one, or the
        # main window this view is shown in.
        root = self.get_root() if hasattr(self, "get_root") else None

        def chosen(source, result) -> None:
            try:
                file = source.open_finish(result)
            except GLib.Error:
                return                      # dismissed
            path = file.get_path() if file is not None else None
            if path:
                self._use_key_file(uid, path, kind)

        dialog.open(root if isinstance(root, Gtk.Window) else None, None, chosen)

    def _use_key_file(self, uid: int, path: str, kind: str) -> None:
        """Write *path* into line *uid*. (Flatpak: the portal path is mapped
        to the host path in M4, see docs/architecture.md.)"""
        if self.editor.set_option(uid, "value", fields.home_relative(path)):
            self.editor.commit_typing()
            self._after_structure()

    def fix_key(self, path: str) -> None:
        if fields.fix_key_permissions(path):
            text = _("Only you can read {path} now.").format(path=fields.home_relative(path))
        else:
            text = _("The permissions of {path} could not be changed.").format(
                path=fields.home_relative(path)
            )
        self._toasts.add_toast(Adw.Toast.new(text))

    def delete_option(self, uid: int) -> None:
        self._after_structure(self.editor.delete_option(uid))

    def patterns_typed(self, uid: int, text: str) -> None:
        self._after_typing(self.editor.set_patterns(uid, text))

    def note_typed(self, uid: int, text: str) -> None:
        self._after_typing(self.editor.set_note(uid, text))

    def option_typed(self, uid: int, field: str, text: str) -> None:
        self._after_typing(self.editor.set_option(uid, field, text))

    # -- the Raw view -------------------------------------------------------

    def raw_text_changed(self) -> None:
        self._update_chrome()

    def _selected_lines(self, lines: Optional[LineMap] = None) -> tuple:
        """The first and last line the selected block has in the text."""
        block = self.editor.find_block(self.selected_uid)
        if block is None:
            return (0, 0)
        lines = lines or self.editor.lines
        owned = [lines.headers.get(block.uid, 0)] + [
            lines.options.get(option.uid, 0) for option in block.options
        ]
        owned = [line for line in owned if line]
        return (min(owned), max(owned)) if owned else (0, 0)

    def _mark_selection_in_raw(self, *, scroll: bool = True) -> None:
        self.raw.mark_block(
            *self._selected_lines(), scroll=scroll and not self._selecting_from_raw
        )

    def raw_cursor_moved(self, line: int) -> None:
        """The cursor is on *line* of the Raw view: the block that line
        belongs to is the selected one."""
        uid = self.editor.owner_of_line(line)
        if uid is None:
            return
        owner, _option = self.editor.find_option(uid)
        block_uid = owner.uid if owner is not None else uid
        if block_uid == self.selected_uid:
            return
        self._selecting_from_raw = True     # the text is where the eye is
        try:
            self.select_block(block_uid)
        finally:
            self._selecting_from_raw = False

    def apply_raw(self) -> None:
        text = self.raw.text()
        self.raw.discard()
        self.editor.replace_text(text)
        self._after_structure()

    def discard_raw(self) -> None:
        self.raw.discard()
        self._update_chrome()

    def _on_page_shown(self, *_args) -> None:
        name = self.stack.get_visible_child_name()
        self.effective.set_shown(name == "effective")
        self.raw.set_shown(name == "raw")
        if name == "raw":
            self._mark_selection_in_raw()

    # -- history -------------------------------------------------------------

    def _cancel_history_timer(self) -> None:
        if self._history_source:
            GLib.source_remove(self._history_source)
            self._history_source = 0

    def _schedule_history(self) -> None:
        """A snapshot once typing pauses, so undo steps over whole edits."""
        self._cancel_history_timer()

        def fire():
            self._history_source = 0
            self.editor.commit_typing()
            self._update_chrome()
            return False

        self._history_source = GLib.timeout_add(_HISTORY_DELAY_MS, fire)

    def _history_key(self, step: Callable[[], None]) -> bool:
        """Ctrl+Z and its kin. False leaves the key to whoever has it: the
        Raw view's text, which has an undo of its own."""
        if self.raw.owns_focus(self.get_focus()):
            return False
        step()
        return True

    def undo(self) -> None:
        self._cancel_history_timer()
        if self.editor.undo():
            self._show_draft(evaluate_now=True)

    def redo(self) -> None:
        self._cancel_history_timer()
        if self.editor.redo():
            self._show_draft(evaluate_now=True)

    # ------------------------------------------------------------------
    # selection
    # ------------------------------------------------------------------

    def block_picked(self, uid: Optional[int]) -> None:
        """A block clicked (or reached with the keys) in the sidebar.

        Picking a block means "show me this one": a host the window put in
        question on its own (a source followed from Effective, a host name
        searched for, ``go_to`` with *pin*) gives way to the block's own,
        so Effective follows the selection. A host the user typed stays
        (#18): Unpin gives the question back to the blocks."""
        self.select_block(uid, execute=True)
        if self._pinned_host and not self._pin_explicit:
            self._check_from_search = False
            self._set_typed("")
            self._target_changed(idle=not self._answer_ready(), execute=True)

    def select_block(self, uid: Optional[int], *, execute: bool = False) -> None:
        """Select a block, from the sidebar or the Raw view: the one shown,
        the one Alt+arrows move, and, unless a host is kept in question,
        the one that says which host OpenSSH is asked about. *execute*:
        picked by the user (a click), so its answer may run trusted
        commands; the Raw view's cursor moving does not."""
        if uid == self.selected_uid:
            return
        before = self._question()
        block = self.editor.find_block(uid)
        self.selected_uid = block.uid if block is not None else None
        if block is not None:
            self._selected_index = self.editor.blocks.index(block)
        self.sidebar.select(self.selected_uid)
        self.structured.show(block)
        self._mark_selection_in_raw()
        if self._question() != before:
            # An answer had already is shown with the selection, in the same
            # frame. One that must be asked for is asked from the idle
            # loop, so the selection is painted first.
            self._target_changed(idle=not self._answer_ready(), execute=execute)
        else:
            self._show_answer()             # the block's own lines and status

    def source_file(self, path: str) -> Optional[str]:
        """The file of the configuration a source names, as the backend
        names it ("" is the root), or None when it is none of them (the
        system-wide file, OpenSSH's own): there is nothing to open then."""
        if not path:
            return None
        for ref in self._files[1:]:
            if ref.file == path:
                return ref.file
        evaluation = self._evaluation
        system = evaluation.system_config if evaluation is not None else ""
        if self._file and path != system:
            # Seen from an included file, the one other file a line can be
            # in is the root, which the backend names by no path.
            return ""
        return None

    def reveal_source(self, path: str, line: int) -> None:
        """Show line *line* of another file of the configuration (a source
        in the Effective view). Unsaved changes are asked about first, as
        for any other file. A jump: Back returns."""
        file = self.source_file(path)
        if file is None:
            return
        self._remember()
        host = self.target_text()       # the host being read about stays
        self.go_to(file=file, line=line, host=host, pin=bool(host))
        self._jumped(messages.where(path, line, ""))

    def reveal_line(self, line: int) -> None:
        """Show the option or block the draft has at *line* (a source in
        the Effective view, a No effect label). A jump: Back returns."""
        uid = self.editor.owner_of_line(line, self._evaluated_lines)
        if uid is None:
            return
        self._remember()
        owner, _option = self.editor.find_option(uid)
        # The line belongs to the answer on screen: the host it is about
        # stays the one checked, as a typed one, whichever block the line
        # turns out to be in.
        if not self._typed_host():
            self._set_typed(self.target_text())
        self.show_page("structured")
        self.select_block(owner.uid if owner is not None else uid)
        GLib.idle_add(lambda: (self.structured.reveal(uid), False)[1])
        block = owner if owner is not None else self.editor.find_block(uid)
        self._jumped(messages.where(
            "", line, messages.block_title(block.kind, block.patterns) if block else ""
        ))

    def can_open_terminal(self) -> bool:
        """Whether a host named can be connected to in the Test Terminal:
        the window can start one (the application's editor window) and the
        terminal widget is installed."""
        from .terminal_support import terminal_module

        return callable(getattr(self, "start_test", None)) and terminal_module() is not None

    def open_terminal(self, host: str) -> None:
        """Connect to *host* in the Test Terminal, with the draft as it is."""
        if host and self.can_open_terminal():
            self.start_test("terminal", host)

    def follow_host(self, host: str) -> None:
        """Show the block of *host* (an Applies To chip). A jump."""
        self._remember()
        self.go_to(host=host)
        block = self.editor.find_block(self.selected_uid)
        if block is not None:
            self._jumped(messages.block_title(block.kind, block.patterns))

    def reveal_option(self, uid: int) -> None:
        """Show option *uid* of the block on screen in Directives (the
        Problems tile). A jump."""
        self._remember()
        self.show_page("structured")
        GLib.idle_add(lambda: (self.structured.reveal(uid), False)[1])
        line = self.editor.lines.options.get(uid, 0)
        block = self.editor.find_block(self.selected_uid)
        self._jumped(messages.where(
            "", line, messages.block_title(block.kind, block.patterns) if block else ""
        ))

    # -- back and forward ------------------------------------------------------

    def _place(self) -> dict:
        """Where the person is: the file, the block (and its line, should
        the block be gone), the view, the host in question, the scroll."""
        uid = self.selected_uid
        return {
            "file": self._file,
            "uid": uid,
            "line": self.editor.lines.headers.get(uid, 0) if uid is not None else 0,
            "page": self.stack.get_visible_child_name(),
            "pinned": self._pinned_host,
            "scroll": self.structured.page.get_vadjustment().get_value(),
        }

    def _remember(self) -> None:
        """A link is followed: the place it leaves can be gone back to."""
        self._back.append(self._place())
        del self._back[:-50]
        self._forward.clear()

    def _restore(self, place: dict) -> None:
        if place["file"] != self._file:
            self.go_to(file=place["file"], line=place["line"])
            return
        uid = place["uid"]
        if self.editor.find_block(uid) is None and place["line"]:
            uid = self.editor.owner_of_line(place["line"], self.editor.lines)
        if self.editor.find_block(uid) is not None:
            self.select_block(uid)
        if place["pinned"] != self._pinned_host and not self._pin_explicit:
            self._set_typed(place["pinned"])
            self._target_changed(execute=True)
        self.show_page(place["page"])
        scroll = place["scroll"]
        GLib.idle_add(lambda: (self.structured.page.get_vadjustment().set_value(scroll), False)[1])

    def go_back(self) -> bool:
        """Alt+Left, or the toast's Back: the place before the last jump."""
        if not self._back:
            return False
        self._forward.append(self._place())
        self._dismiss_jump_toast()
        self._restore(self._back.pop())
        return True

    def go_forward(self) -> bool:
        """Alt+Right: the place a Back left."""
        if not self._forward:
            return False
        self._back.append(self._place())
        self._dismiss_jump_toast()
        self._restore(self._forward.pop())
        return True

    def _jumped(self, place: str) -> None:
        """Say where a link went, with Back (one toast at a time)."""
        self._dismiss_jump_toast()
        toast = Adw.Toast(title=messages.jump_text(place), button_label=_("Back"))
        toast.connect("button-clicked", lambda *_a: self.go_back())
        self._jump_toast = toast
        self._toasts.add_toast(toast)

    def _dismiss_jump_toast(self) -> None:
        if self._jump_toast is not None:
            self._jump_toast.dismiss()
            self._jump_toast = None

    # ------------------------------------------------------------------
    # asking OpenSSH
    # ------------------------------------------------------------------

    def _request(self) -> Optional[EvaluateSshConfigDraftRequest]:
        target = parse_target(self.target_text())
        host = target.host
        if not host or any(char.isspace() for char in host):
            return None
        try:
            return EvaluateSshConfigDraftRequest(
                text=self.editor.text, host=host, user=target.user, port=target.port,
                file=self._file,
            )
        except (TypeError, ValueError):
            return None

    def _schedule_evaluation(
        self, *, now: bool = False, idle: bool = False, execute: bool = False
    ) -> None:
        """Ask OpenSSH again. *execute*: the user asked for this answer, so
        trusted commands may run for it; the next question scheduled
        without it (an edit) takes that back."""
        self._evaluate_execute = execute
        self._queue_problems()
        if self._evaluate_source:
            GLib.source_remove(self._evaluate_source)
            self._evaluate_source = 0
        if not self._loaded:
            return
        if now:
            self._evaluate()
        elif idle:
            self._evaluate_source = GLib.idle_add(self._evaluate)
        else:
            self._evaluate_source = GLib.timeout_add(_EVALUATE_DELAY_MS, self._evaluate)

    # -- answers already had ------------------------------------------------
    #
    # Asking OpenSSH takes a moment, and a selection must show at once what
    # applies. So an answer is kept for as long as the draft it is about
    # stands, and the hosts the configuration names are asked about ahead
    # of time, in the background: a selection then finds its answer
    # waiting. One question is put to the backend at a time, since a newer
    # one from this window would make it drop the one before.

    def _answer_cache(self) -> dict:
        """The answers had for the draft as it is, by :func:`_answer_key`.
        Another draft, file or trust in its commands starts afresh."""
        key = (self.editor.serial, self._file, self._trust_serial)
        if key != self._answers_key:
            self._answers_key, self._answers = key, {}
        return self._answers

    def _forget_answers(self) -> None:
        self._answers_key, self._answers = None, {}

    def _ask(self, request, cache: dict, key: tuple, execute: bool = False):
        """Ask the backend (from a worker thread) and keep an answer that is
        one. *cache* is the draft's own: a draft since replaced is not
        given this answer. *execute*: trusted commands may run for it."""
        with self._ask_lock:
            answer = self._client.evaluate_ssh_config_draft(request, execute=execute)
        if answer.evaluated:
            cache[key] = answer
        return answer

    def _ask_once(self, request, execute: bool = False):
        """Ask the backend a question whose answer is not kept (the check a
        save makes, the one at opening), in turn with the others."""
        with self._ask_lock:
            return self._client.evaluate_ssh_config_draft(request, execute=execute)

    def _schedule_prefetch(self) -> None:
        if self._prefetch_source:
            GLib.source_remove(self._prefetch_source)
        self._prefetch_source = GLib.timeout_add(_PREFETCH_DELAY_MS, self._prefetch)

    def _prefetch(self) -> bool:
        """Ask about every host the configuration names that has no answer
        yet, quietly. Stops at the first answer that is not one (a command
        waiting for consent, a rejected draft): every host would get it."""
        self._prefetch_source = 0
        if self._prefetching or not self._loaded or self._closing:
            return False
        cache = self._answer_cache()
        text, file = self.editor.text, self._file
        # Commands run only once trusted (the backend checks every one): an
        # untrusted command stops this at once.
        allowed: tuple = ()
        wanted = list(plain_host_names(self.editor.blocks))
        for block in self.editor.blocks:
            if not block.disabled:
                wanted.extend(name for name in sample_hosts(block) if name not in wanted)
        names = [name for name in wanted[:_PREFETCH_HOSTS] if _answer_key(name) not in cache]
        if not names:
            return False
        self._prefetching = True

        def work() -> None:
            try:
                for name in names:
                    if cache is not self._answers or self._closing:
                        return              # the draft moved on
                    try:
                        request = EvaluateSshConfigDraftRequest(
                            text=text, host=name, allowed_exec=allowed, file=file
                        )
                    except (TypeError, ValueError):
                        continue
                    if not self._ask(request, cache, _answer_key(name)).evaluated:
                        return
            except Exception:
                logger.debug("prefetch stopped", exc_info=True)
            finally:
                self._prefetching = False
            # The route through jump hosts names hosts asked about here.
            GLib.idle_add(lambda: (None if self._closing else self._show_answer(), False)[1])

        threading.Thread(
            target=work, daemon=True, name="sshtune-editor-prefetch"
        ).start()
        return False

    def _evaluate(self) -> bool:
        self._evaluate_source = 0
        execute, self._evaluate_execute = self._evaluate_execute, False
        # Every question, the empty one included, outdates the ones before:
        # an answer still on its way for another host must not come back.
        self._request_serial = serial = self._request_serial + 1
        request = self._request()
        draft_serial, lines = self.editor.serial, self.editor.lines
        cache = self._answer_cache()

        def show(result) -> None:
            if isinstance(result, tuple):       # a pattern block's answer
                self._evaluation, self._related = None, (*result, lines)
            else:
                self._evaluation, self._related = result, None
                self._evaluated_serial = draft_serial
                self._evaluated_lines = lines
            self._show_answer()
            self._schedule_prefetch()

        work = None
        if request is not None:
            key = _answer_key(request.host, request.user, request.port)
            if key in cache:
                show(cache[key])                # had already: shown at once
                return False
            work = lambda: self._ask(request, cache, key, execute)  # noqa: E731
        else:
            block = self._pattern_block()
            if block is not None:
                had, work = self._related_work(block, serial, cache, execute)
                if had is not None:
                    show(had)
                    return False
        if work is None:
            self._evaluation = self._related = None
            self._show_answer()
            self._schedule_prefetch()
            return False

        def done(result, error) -> None:
            if serial != self._request_serial:
                return          # a newer question was asked meanwhile
            if isinstance(error, SshtuneError) and error.code is ErrorCode.OPERATION_CANCELLED:
                return          # the backend dropped it for a newer question
            if error is not None:
                logger.debug("draft evaluation failed", exc_info=error)
                self._evaluation = self._related = None
                self._show_answer()
                self._show_answer_banner(
                    _("OpenSSH could not be asked about this configuration.")
                )
                return
            if isinstance(result, tuple) and result[0] is None:
                return                          # given up for a newer question
            show(result)

        self._run(work, done)
        return False

    def _answer_ready(self) -> bool:
        """Whether the question as it stands has its answer already."""
        cache = self._answer_cache()
        request = self._request()
        if request is not None:
            return _answer_key(request.host, request.user, request.port) in cache
        block = self._pattern_block()
        if block is None:
            return True                         # nothing to ask
        listed = plain_host_names(self.editor.blocks)
        candidates = listed + [name for name in sample_hosts(block) if name not in listed]
        return all(_answer_key(name) in cache for name in candidates)

    def _question(self) -> tuple:
        """What OpenSSH is asked: a host, or a pattern block's hosts."""
        block = self._pattern_block()
        return (self.target_text(), block.uid if block is not None else None)

    def _pattern_block(self):
        """The selected block when it names no host of its own (a pattern,
        a Match rule) and no host is typed."""
        if self._typed_host():
            return None
        block = self.editor.find_block(self.selected_uid)
        if block is None or block.disabled or block.kind == GLOBAL:
            return None
        if not block.patterns.strip() or first_host_name(block):
            return None
        return block

    def _related_work(self, block, serial: int, cache: dict, execute: bool = False) -> tuple:
        """The question a pattern block stands for: which blocks apply to a
        host it applies to? ``(answer had already or None, work to get it)``.

        A pattern is no host, and OpenSSH is only ever asked about a host.
        So it is asked about each host the configuration spells out (and a
        name made up from the pattern, for a pattern no listed host fits):
        the hosts whose answer has the block are the ones it applies to,
        and every block in those answers is related to it. An answer that
        is not one (a command waiting for consent, a rejected draft) is
        returned as it is, to be shown like any other.
        """
        # Asked without any agreed Match exec command: the agreement was
        # for one host, and this asks about every host of the configuration.
        text, allowed = self.editor.text, ()
        file = self._file
        header = self.editor.lines.headers.get(block.uid, 0)
        listed = plain_host_names(self.editor.blocks)
        candidates = listed + [name for name in sample_hosts(block) if name not in listed]

        def gather(answer_for) -> object:
            related: set = set()
            hosts = []
            for name in candidates:
                answer = answer_for(name)
                if answer is None:
                    continue
                if not answer.evaluated:
                    return answer
                if header in answer.matched_blocks:
                    related.update(answer.matched_blocks)
                    if name in listed:
                        hosts.append(name)
            return (related, tuple(hosts))

        if all(_answer_key(name) in cache for name in candidates):
            return gather(lambda name: cache[_answer_key(name)]), None

        class _Superseded(Exception):
            pass

        def ask(name):
            if _answer_key(name) in cache:
                return cache[_answer_key(name)]
            if serial != self._request_serial:
                raise _Superseded()
            try:
                request = EvaluateSshConfigDraftRequest(
                    text=text, host=name, allowed_exec=allowed, file=file
                )
            except (TypeError, ValueError):
                return None
            return self._ask(request, cache, _answer_key(name), execute)

        def work():
            try:
                return gather(ask)
            except _Superseded:
                return (None, ())

        return None, work

    def _host_header_end(self, header) -> None:
        """Pack the host's own buttons at the end of the header bar."""

    def trust_changed(self) -> None:
        """Trust in the configuration's commands changed elsewhere (the
        Allowed Commands dialog): what was answered before is of another
        question; ask again."""
        self._trust_serial += 1
        self._forget_answers()
        self._schedule_evaluation(now=True)

    def _allow_exec(self) -> None:
        """Trust the commands the banner lists, word for word, for this
        configuration, and ask again. Kept: the configuration opened later
        runs them without asking; an edited command asks again."""
        evaluation = self._evaluation
        if evaluation is None or not evaluation.pending_exec:
            return
        try:
            self._client.trust_commands(evaluation.pending_exec)
        except OSError:
            logger.error("Could not save trusted commands", exc_info=True)
            self._show_answer_banner(messages.trust_not_saved_text())
            return
        self._trust_serial += 1
        self._forget_answers()
        self._schedule_evaluation(now=True, execute=True)

    def _run_exec(self) -> None:
        """Run the trusted commands this one answer needs, once: the user
        asked for it (the banner's Run)."""
        self._schedule_evaluation(now=True, execute=True)

    def _show_answer(self) -> None:
        """Hand OpenSSH's answer (or its absence) to the views."""
        self.effective.set_host(self.target_text(), self._typed_host())
        evaluation = self._evaluation
        related = self._related if evaluation is None else None
        lines = self._evaluated_lines if evaluation is not None else self.editor.lines
        if related is not None:
            lines = related[2]
        if evaluation is None:
            self._show_answer_banner("")
        elif self._evaluated_serial == self.editor.serial:
            if evaluation.pending_exec:
                self._show_answer_banner(
                    messages.pending_exec_text(evaluation),
                    messages.allow_exec_button(), self._allow_exec,
                )
            elif evaluation.blocked_exec:
                self._show_answer_banner(
                    messages.blocked_exec_text(evaluation),
                    messages.run_exec_button(), self._run_exec,
                )
            elif evaluation.errors:
                self._show_answer_banner(messages.error_text(evaluation.errors[0]))
            elif not evaluation.sources_complete:
                self._show_answer_banner(messages.sources_incomplete_text())
            else:
                self._show_answer_banner("")
        answered = bool(evaluation and evaluation.evaluated)
        matched = set(evaluation.matched_blocks) if answered else set()
        if related is not None:
            answered, matched = True, related[0]
        # Whether the selected block applies is said in its own view. The
        # sidebar lists every block alike, whatever applies (the user found
        # blocks dimmed for another host unexplained).
        applies_selected = None
        block = self.editor.find_block(self.selected_uid)
        if answered and block is not None and not block.disabled:
            applies_selected = block.kind == GLOBAL or lines.headers.get(block.uid, 0) in matched
        target = parse_target(self.target_text())
        user, host = target.user, target.host
        self.structured.show_answer(AnswerView(
            evaluation, lines, host=host, applies=applies_selected,
            related_hosts=related[1] if related is not None else None,
            current=self._evaluated_serial == self.editor.serial,
        ))
        block_lines = frozenset()
        if block is not None:
            block_lines = frozenset(
                line for line in [lines.headers.get(block.uid, 0)] + [
                    lines.options.get(option.uid, 0) for option in block.options
                ] if line
            )
        self.effective.show(Answer(
            evaluation, list(self.editor.blocks), lines, user, host,
            note=messages.related_note(related[1]) if related is not None else "",
            block_lines=block_lines, port=target.port, config_arg=self._config_arg(),
        ))

    def _config_arg(self) -> str:
        """``-F <root>`` when ``ssh`` reads the configuration only that way
        (any root but ~/.ssh/config), for the command the views show."""
        root = getattr(getattr(self._client, "store", None), "root_path", None)
        if root is None:
            return ""
        from ..core.ssh_config_effective import launch_config_file
        from ..core.store import display_name

        if launch_config_file(str(root)) is None:
            return ""
        return "-F " + display_name(root)


    # ------------------------------------------------------------------
    # problems ssh would complain about (sshtune.core.diagnostics)
    # ------------------------------------------------------------------

    def _build_problems_button(self, header) -> None:
        self._problems_source = 0
        self._problems_serial = 0
        self.problems_list = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
        self.problems_list.add_css_class("boxed-list")
        self.problems_list.connect("row-activated", self._on_problem_activated)
        self.problems_list.set_size_request(440, -1)
        scroller = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER, propagate_natural_height=True,
            propagate_natural_width=True, max_content_height=420,
        )
        scroller.set_child(self.problems_list)
        popover = Gtk.Popover(child=scroller)
        self.problems_label = Gtk.Label()
        box = Gtk.Box(spacing=6)
        box.append(Gtk.Image.new_from_icon_name("dialog-warning-symbolic"))
        box.append(self.problems_label)
        # In a narrow window the count alone (the tooltip says the rest).
        self.problems_count = Gtk.Label(visible=False)
        box.append(self.problems_count)
        self.problems_button = Gtk.MenuButton(child=box, popover=popover)
        self.problems_button.add_css_class("flat")
        self.problems_button.set_visible(False)
        header.pack_end(self.problems_button)
        self.problems: tuple = ()

    def _queue_problems(self) -> None:
        if not hasattr(self, "_problems_source") or not hasattr(self._client, "problems"):
            return
        if self._problems_source:
            GLib.source_remove(self._problems_source)
        self._problems_source = GLib.timeout_add(400, self._refresh_problems)

    def _refresh_problems(self) -> bool:
        self._problems_source = 0
        if not self._loaded:
            return False
        self._problems_serial += 1
        serial = self._problems_serial
        texts = None
        current = self._file_path()
        if current is not None and (self.editor.dirty or self.raw.pending):
            texts = {current: self.editor.text}

        def done(result, error) -> None:
            if serial != self._problems_serial:
                return              # a newer check is on its way
            if error is not None:
                logger.debug("Problems could not be checked", exc_info=error)
                result = ()
            self._show_problems(tuple(result))

        self._run(lambda: self._client.problems(texts), done)
        return False

    def _file_path(self) -> Optional[str]:
        """The path of the file on screen."""
        if self._file:
            return self._file
        root = getattr(getattr(self._client, "store", None), "root_path", None)
        return str(root) if root is not None else None

    def _show_problems(self, problems: tuple) -> None:
        self.problems = problems
        while (row := self.problems_list.get_first_child()) is not None:
            self.problems_list.remove(row)
        root = str(getattr(getattr(self._client, "store", None), "root_path", "") or "")
        from ..core import diagnostics
        from ..core.store import display_name

        for finding in problems:
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(messages.finding_text(finding)),
                subtitle=GLib.markup_escape_text(
                    display_name(finding.file) + (f":{finding.line}" if finding.line else "")
                ),
                activatable=bool(finding.line),
            )
            row.set_title_lines(3)
            icon = Gtk.Image.new_from_icon_name(
                "dialog-error-symbolic" if finding.severity == diagnostics.ERROR
                else "dialog-warning-symbolic"
            )
            if finding.severity == diagnostics.ERROR:
                icon.add_css_class("error")
            else:
                icon.add_css_class("warning")
            row.add_prefix(icon)
            row._finding = finding
            row._file = "" if finding.file == root else finding.file
            self.problems_list.append(row)
        self.problems_label.set_label(messages.problems_title(len(problems)))
        self.problems_count.set_label(str(len(problems)))
        self.problems_button.set_tooltip_text(messages.problems_title(len(problems)))
        self.problems_button.set_visible(bool(problems))

    def _on_problem_activated(self, _list, row) -> None:
        finding = getattr(row, "_finding", None)
        if finding is None or not finding.line:
            return
        self.problems_button.popdown()
        self._remember()
        self.go_to(file=row._file, line=finding.line)


class AdvancedConfigWindow(AdvancedConfigBase, Adw.Window):
    """Advanced Configuration as a window of its own."""

    def _host_setup(self, parent) -> None:
        if parent is not None:
            self.set_transient_for(parent)
        self.set_default_size(1280, 820)
        self.set_title(_("Advanced Configuration"))
        self.connect("close-request", self._on_close_request)

    def _host_set_content(self, widget) -> None:
        self.set_content(widget)

    def _host_min_size(self):
        return _MIN_WIDTH, _MIN_HEIGHT

    def _host_close(self) -> None:
        self.close()

    def _host_dirty_changed(self) -> None:
        title = _("Advanced Configuration") + (" •" if self.dirty else "")
        if self.get_title() != title:
            self.set_title(title)
