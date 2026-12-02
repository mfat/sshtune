"""Quick Check and Test Terminal: a window of their own.

Both test the editor's draft as it is when started (Run Again takes the
draft as it is then), with the user's own ssh. What the connection did is
shown beside it: each leg (jump hosts, then the destination) and its
stages, the configuration lines ssh applied, what ssh said, and the log.
"""
from __future__ import annotations

import logging
import os
import threading
from gettext import gettext as _
from typing import Callable, Optional, Tuple

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, GLib, Gtk, Pango  # noqa: E402

from ..core import connection_test as ct  # noqa: E402
from ..core import trace as t  # noqa: E402
from ..core.target import Target  # noqa: E402
from . import connection_test_messages as messages  # noqa: E402
from ..platform.detect import is_macos  # noqa: E402
from ..platform.flatpak import in_flatpak  # noqa: E402
from .terminal_support import terminal_module  # noqa: E402

logger = logging.getLogger(__name__)

QUICK, TERMINAL = "quick", "terminal"
#: Quick Check stopped where only someone at a terminal can go on.
_NEEDS_TERMINAL = (t.OUTCOME_NEEDS_PASSPHRASE, t.OUTCOME_NEEDS_PASSWORD,
                   t.OUTCOME_HOSTKEY_UNKNOWN)
_ICONS = {t.OK: "emblem-ok-symbolic", t.FAILED: "dialog-error-symbolic",
          t.NOT_REACHED: "content-loading-symbolic"}


class TracePanel(Gtk.ScrolledWindow):
    """What the connection did, refreshed as the log grows."""

    def __init__(self, on_show_line: Optional[Callable[[str, int], None]] = None) -> None:
        super().__init__(hscrollbar_policy=Gtk.PolicyType.NEVER, vexpand=True)
        self._on_show_line = on_show_line
        self.page = Adw.PreferencesPage()
        self.set_child(self.page)
        self._groups = []
        self.outcome = Adw.PreferencesGroup()
        self.outcome_label = Gtk.Label(xalign=0, wrap=True, selectable=True)
        self.outcome_label.add_css_class("title-4")
        self.outcome.add(self.outcome_label)
        self.page.add(self.outcome)
        self.log_view = Gtk.TextView(editable=False, monospace=True, cursor_visible=False)
        self.log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self.log_group = Adw.PreferencesGroup(title=_("Log"))
        frame = Gtk.Frame(child=self.log_view)
        self.log_group.add(frame)

    def show(self, trace: t.Trace, outcome: str, *, append: str = "") -> None:
        self.outcome_label.set_label(outcome)
        for group in self._groups:
            self.page.remove(group)
        self._groups = []
        legs = trace.shown_legs()
        count = len(legs)
        for index, leg in enumerate(legs):
            group = Adw.PreferencesGroup(title=GLib.markup_escape_text(
                messages.leg_title(leg, index, count)))
            for stage in t.STAGES:
                state = leg.stages[stage]
                row = Adw.ActionRow(title=messages.stage_title(stage))
                row.set_subtitle(GLib.markup_escape_text(messages.stage_detail(leg, stage)))
                row.set_subtitle_selectable(True)
                icon = Gtk.Image.new_from_icon_name(_ICONS[state])
                if state == t.OK:
                    icon.add_css_class("success")
                elif state == t.FAILED:
                    icon.add_css_class("error")
                else:
                    icon.add_css_class("dim-label")
                row.add_prefix(icon)
                group.add(row)
            self._add(group)
        if trace.config_applied:
            group = Adw.PreferencesGroup(title=_("Configuration Applied"))
            for file, line, pattern in trace.config_applied:
                row = Adw.ActionRow(title=GLib.markup_escape_text(
                    messages.applied_text(file, line, pattern)))
                if self._on_show_line is not None:
                    row.set_activatable(True)
                    row.add_suffix(Gtk.Image.new_from_icon_name("go-next-symbolic"))
                    row.connect("activated", lambda _r, f=file, n=line: self._on_show_line(f, n))
                group.add(row)
            self._add(group)
        if trace.messages:
            group = Adw.PreferencesGroup(title=_("Messages from ssh"))
            label = Gtk.Label(label="\n".join(trace.messages), xalign=0, wrap=True,
                              selectable=True)
            label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.add_css_class("monospace")
            group.add(label)
            self._add(group)
        self._add(self.log_group)
        if append:
            buffer = self.log_view.get_buffer()
            buffer.insert(buffer.get_end_iter(), append)

    def clear_log(self) -> None:
        self.log_view.get_buffer().set_text("")

    def _add(self, group) -> None:
        if group.get_parent() is not None:
            self.page.remove(group)
        self.page.add(group)
        self._groups.append(group)


class ConnectionTestWindow(Adw.Window):
    """One test of one target. *draft* returns ``(text, file)`` of the
    editor's draft; *editor* is the editor window (its backend, and where
    a configuration line is shown)."""

    def __init__(self, editor, mode: str, target: Target,
                 draft: Callable[[], Tuple[str, str]]) -> None:
        super().__init__(transient_for=None, default_width=1100 if mode == TERMINAL else 640,
                         default_height=720)
        self._editor = editor
        self._backend = editor._client
        self._mode = mode
        self._target = target
        self._draft = draft
        self._launch: Optional[ct.Launch] = None
        self._pty = None
        self._log_path = ""
        self._log_offset = 0
        self._poll_source = 0
        self._cancel = threading.Event()
        self._running = False
        self._trace = t.Trace()
        name = " ".join(target.ssh_args())
        self.set_title(
            (_("Quick Check — {target}") if mode == QUICK else _("Test Terminal — {target}"))
            .format(target=name)
        )
        view = Adw.ToolbarView()
        header = Adw.HeaderBar()
        self.again = Gtk.Button(icon_name="view-refresh-symbolic", tooltip_text=_("Run Again"))
        self.again.connect("clicked", lambda *_a: self.start())
        header.pack_start(self.again)
        self.stop_button = Gtk.Button(label=_("Stop"))
        self.stop_button.connect("clicked", lambda *_a: self.stop())
        header.pack_end(self.stop_button)
        # Quick Check cannot type a passphrase, a password or a yes to a
        # new host key: the Test Terminal can.
        self.terminal_button = Gtk.Button(label=_("Open Test Terminal"))
        self.terminal_button.add_css_class("suggested-action")
        self.terminal_button.connect("clicked", lambda *_a: self._open_terminal())
        self.terminal_button.set_visible(False)
        header.pack_end(self.terminal_button)
        view.add_top_bar(header)
        self.banner = Adw.Banner(button_label=_("Allow"))
        self.banner.set_use_markup(False)
        self.banner.connect("button-clicked", self._on_allow)
        view.add_top_bar(self.banner)
        self.panel = TracePanel(self._show_line)
        if mode == TERMINAL:
            module = terminal_module()
            self.terminal = module.Terminal()
            self.terminal.set_hexpand(True)
            self.terminal.set_vexpand(True)
            scroller = Gtk.ScrolledWindow(child=self.terminal)
            paned = Gtk.Paned(orientation=Gtk.Orientation.HORIZONTAL, wide_handle=True)
            paned.set_start_child(scroller)
            paned.set_end_child(self.panel)
            paned.set_resize_end_child(False)
            paned.set_shrink_end_child(False)
            paned.set_position(620)
            self.panel.set_size_request(380, -1)
            view.set_content(paned)
            self._add_terminal_keys()
        else:
            self.terminal = None
            view.set_content(self.panel)
        self.set_content(view)
        self._pending: Tuple[str, ...] = ()
        self.connect("close-request", self._on_close)

    # -- running -------------------------------------------------------------------

    def start(self) -> None:
        """Check what the connection would run, then run it."""
        if self._running:
            return
        self.stop_button.set_sensitive(False)
        self.again.set_sensitive(False)
        self.terminal_button.set_visible(False)
        self.banner.set_revealed(False)
        self._trace = t.Trace()
        self.panel.clear_log()
        self.panel.show(self._trace, _("Checking the configuration…"))
        text, file = self._draft()
        local = self._mode == TERMINAL

        def work():
            ready = ct.readiness(self._backend, text, file, self._target, local=local)
            launch = ct.prepare(self._backend, text, file) if ready.ready else None
            return ready, launch

        def done(result):
            ready, launch = result
            if not ready.ready:
                self.again.set_sensitive(True)
                if ready.incomplete:
                    # Allowing what was seen would not help: a hop not
                    # inspected may run anything.
                    self._pending = ()
                    self.banner.set_title(messages.incomplete_text(ready.incomplete))
                    self.banner.set_button_label(None)
                elif ready.pending:
                    self._pending = ready.pending
                    self.banner.set_title(messages.pending_commands_text(ready.pending))
                    self.banner.set_button_label(_("Allow"))
                else:
                    self._pending = ()
                    self.banner.set_title("\n".join(ready.errors))
                    self.banner.set_button_label(None)
                self.banner.set_revealed(True)
                self.panel.show(self._trace, _("Not started."))
                return
            if launch is None:
                self.again.set_sensitive(True)
                self.panel.show(self._trace, _("The configuration does not read this file."))
                return
            self._launch = launch
            if self._mode == QUICK:
                self._run_quick()
            else:
                self._run_terminal()

        self._in_thread(work, done)

    def _in_thread(self, work, done) -> None:
        def worker():
            try:
                result = work()
            except Exception:  # noqa: BLE001 - shown, never lost
                logger.exception("Connection test could not start")
                GLib.idle_add(lambda: (self._failed_to_start(), False)[1])
                return
            GLib.idle_add(lambda: (done(result), False)[1])

        threading.Thread(target=worker, daemon=True, name="sshtune-test").start()

    def _failed_to_start(self) -> None:
        self.again.set_sensitive(True)
        self.panel.show(self._trace, _("The test could not start. See the log."))

    def _run_quick(self) -> None:
        self._running = True
        self._cancel.clear()
        self.stop_button.set_sensitive(True)
        launch, target = self._launch, self._target
        lines = []
        lock = threading.Lock()

        def on_line(line: str) -> None:
            with lock:
                lines.append(line)
            GLib.idle_add(self._drain, lines, lock)

        def work():
            return ct.run_quick_check(launch, target, self._cancel.is_set, on_line)

        def done(result):
            self._drain(lines, lock)
            self._running = False
            launch.cleanup()
            self._launch = None
            self.stop_button.set_sensitive(False)
            self.again.set_sensitive(True)
            self._trace.exit_status = result.exit_status
            text = _("Stopped.") if result.cancelled else messages.outcome_text(
                self._trace, quick=True, timed_out=result.timed_out)
            self.panel.show(self._trace, text)
            self.terminal_button.set_visible(
                terminal_module() is not None and not result.cancelled
                and self._trace.outcome() in _NEEDS_TERMINAL
            )

        self._in_thread(work, done)

    def _drain(self, lines, lock) -> bool:
        with lock:
            taken, lines[:] = list(lines), []
        if taken:
            for line in taken:
                self._trace.feed(line)
            self.panel.show(self._trace, messages.outcome_text(
                self._trace, quick=self._mode == QUICK, finished=False),
                append="".join(line + "\n" for line in taken))
        return False

    def _run_terminal(self) -> None:
        launch = self._launch
        self._log_path = os.path.join(launch.directory, "ssh.log")
        open(self._log_path, "a").close()
        self._log_offset = 0
        try:
            if in_flatpak():
                # The PTY is made on the host, by a helper (gtk/host_pty.py).
                from .host_pty import HostPty

                self._pty = HostPty.spawn(
                    ct.terminal_ssh_argv(launch, self._target), self._log_path,
                    self.terminal.get_columns(), self.terminal.get_rows())
            else:
                argv = ct.terminal_argv(launch, self._target, self._log_path)
                env = [f"{k}={v}" for k, v in ct.ssh_environment().items() if k != "TERM"]
                env.append("TERM=xterm-256color")
                self._pty = terminal_module().Pty.spawn(
                    argv, env, None, self.terminal.get_columns(), self.terminal.get_rows())
        except (GLib.Error, OSError) as error:
            logger.error("Test Terminal could not start ssh: %s", getattr(error, "message", error))
            self._failed_to_start()
            return
        self._pty.attach(self.terminal)
        self._pty.connect("exited", self._on_exited)
        self._running = True
        self.stop_button.set_sensitive(True)
        self.terminal.grab_focus()
        self._poll_source = GLib.timeout_add(150, self._poll_log)

    def _poll_log(self) -> bool:
        try:
            with open(self._log_path, encoding="utf-8", errors="replace") as handle:
                handle.seek(self._log_offset)
                chunk = handle.read()
                self._log_offset = handle.tell()
        except OSError as error:
            if not getattr(self, "_log_error_seen", False):
                self._log_error_seen = True
                logger.warning("Cannot read the ssh log %s: %s", self._log_path, error)
            chunk = ""
        if chunk:
            lines = chunk.split("\n")
            if not chunk.endswith("\n"):
                # Half a line: read again next time.
                self._log_offset -= len(lines[-1].encode("utf-8"))
                lines = lines[:-1]
            else:
                lines = lines[:-1]
            if self._launch is not None:
                lines = [self._launch.name_real_files(line) for line in lines]
            for line in lines:
                self._trace.feed(line)
            self.panel.show(self._trace, messages.outcome_text(
                self._trace, quick=False, finished=False),
                append="".join(line + "\n" for line in lines))
        return self._running

    def _on_exited(self, _pty, status) -> None:
        self._poll_log()
        self._running = False
        self._poll_source = 0
        self._trace.exit_status = status
        self.stop_button.set_sensitive(False)
        self.again.set_sensitive(True)
        outcome = messages.outcome_text(self._trace, quick=False)
        if self._trace.outcome() == t.OUTCOME_OK:
            outcome = _("Logged in; the session has ended.")
        self.panel.show(self._trace, outcome)
        if self._launch is not None:
            self._launch.cleanup()
            self._launch = None

    def _open_terminal(self) -> None:
        window = ConnectionTestWindow(self._editor, TERMINAL, self._target, self._draft)
        window.set_application(self.get_application())
        window.present()
        window.start()
        self.close()

    def stop(self) -> None:
        if self._mode == QUICK:
            self._cancel.set()
        elif self._pty is not None and self._running:
            self._pty.terminate()

    # -- trust -------------------------------------------------------------------------

    def _on_allow(self, *_args) -> None:
        if not self._pending:
            return
        try:
            self._backend.trust_commands(self._pending)
        except OSError:
            logger.error("Could not save trusted commands", exc_info=True)
            return
        self._pending = ()
        self.banner.set_revealed(False)
        self._editor.trust_changed()
        self.start()

    # -- the rest ------------------------------------------------------------------------

    def _show_line(self, file: str, line: int) -> None:
        root = str(self._backend.store.root_path)
        name = "" if file == root else file
        if name and self._editor.source_file(file) is None:
            return                  # the system file: not part of the configuration
        self._editor.present()
        self._editor.go_to(file=name, line=line)

    def _add_terminal_keys(self) -> None:
        keys = Gtk.ShortcutController(scope=Gtk.ShortcutScope.MANAGED)
        keys.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        # Cmd+C / Cmd+V on macOS (Ctrl+C there belongs to the remote side).
        copy, paste = ("<Meta>c", "<Meta>v") if is_macos() else ("<Control><Shift>c", "<Control><Shift>v")
        for accel, method in ((copy, self.terminal.copy_clipboard),
                              (paste, self.terminal.paste_clipboard)):
            keys.add_shortcut(Gtk.Shortcut.new(
                Gtk.ShortcutTrigger.parse_string(accel),
                Gtk.CallbackAction.new(lambda *_a, m=method: (m(), True)[1])))
        self.add_controller(keys)

    def _on_close(self, *_args) -> bool:
        self._running = False
        self._cancel.set()
        if self._pty is not None:
            try:
                self._pty.terminate()
            except Exception:  # noqa: BLE001
                pass
        if self._poll_source:
            GLib.source_remove(self._poll_source)
            self._poll_source = 0
        if self._launch is not None and self._mode == TERMINAL:
            self._launch.cleanup()
            self._launch = None
        return False
