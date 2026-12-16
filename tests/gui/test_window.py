"""The window's M2 features, against real GTK and a real ssh."""
from __future__ import annotations

import pytest


@pytest.fixture
def open_root(gtk_app, wait):
    def open_(root):
        window = gtk_app.open_root(str(root))
        assert wait(lambda: window._loaded)
        return window
    return open_


def test_problems_are_listed_and_lead_to_their_line(gtk_app, tmp_path, open_root, pump, wait):
    root = tmp_path / "config"
    root.write_text(
        "Include sshtune-gui-missing.conf\n"
        "Host web\n    IdentityFile ~/.ssh/sshtune_gui_no_such_key\n"
    )
    window = open_root(root)
    assert wait(lambda: window.problems_button.get_visible(), 5)
    assert [(f.code, f.line) for f in window.problems] == [
        ("include_no_match", 1), ("key_file_missing", 3),
    ]
    window._on_problem_activated(None, window.problems_list.get_row_at_index(1))
    pump(0.5)
    assert window.editor.find_block(window.selected_uid).patterns.strip() == "web"


def test_a_change_on_disk_reloads_or_warns(gtk_app, tmp_path, open_root, pump, wait):
    root = tmp_path / "config"
    root.write_text("Host web\n    User deploy\n")
    window = open_root(root)
    with open(root, "a") as handle:
        handle.write("Host added\n")
    assert wait(lambda: "Host added" in window.editor.text, 6)

    block = next(b for b in window.editor.blocks if b.patterns.strip() == "web")
    option = block.options[0]
    window.editor.set_option(option.uid, "value", "edited")
    window.editor.commit_typing()
    window._after_structure()
    with open(root, "a") as handle:
        handle.write("Host added2\n")
    assert wait(lambda: window.file_banner.get_revealed(), 6)
    assert "edited" in window.editor.text            # the draft is kept


def test_own_save_is_no_news(gtk_app, tmp_path, open_root, pump, wait):
    root = tmp_path / "config"
    root.write_text("Host web\n    User deploy\n")
    window = open_root(root)
    option = window.editor.blocks[0].options[0]
    window.editor.set_option(option.uid, "value", "saved")
    window.editor.commit_typing()
    window._after_structure()
    window.save()
    assert wait(lambda: not window.dirty and not window._saving)
    pump(1.5)
    assert not window.file_banner.get_revealed()


def test_trust_allow_and_take_back(gtk_app, tmp_path, open_root, pump, wait):
    marker = tmp_path / "ran"
    root = tmp_path / "config"
    root.write_text(f'Match exec "touch {marker}"\n    User x\nHost web\n')
    window = open_root(root)
    window.check_host("web")        # one host: the Match block alone names none
    assert wait(lambda: window._evaluation is not None and window._evaluation.pending_exec)
    assert window.banner.get_revealed() and not marker.exists()
    window._allow_exec()
    assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated)
    assert marker.exists()
    window._client.trust.forget(window._client.store.root_path)
    window.trust_changed()
    assert wait(lambda: window._evaluation is not None and bool(window._evaluation.pending_exec))


def test_a_target_with_user_and_port(gtk_app, tmp_path, open_root, pump, wait):
    root = tmp_path / "config"
    root.write_text("Host web\n    User deploy\n    Port 22\n")
    window = open_root(root)
    window.show_page("effective")
    window.check_host("alice@web:2200")
    assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated
                and "port" in window._evaluation.command_line)
    pump(0.5)
    window.effective.fill()
    values = {v.key: v.value for v in window._evaluation.values}
    assert (values["user"], values["port"]) == ("alice", "2200")
    assert window.effective.command.get_label().endswith("-G -l alice -p 2200 web")


def test_recent_roots_and_one_window_per_root(gtk_app, tmp_path, open_root, pump, wait):
    root = tmp_path / "config"
    root.write_text("Host web\n")
    first = open_root(root)
    again = gtk_app.open_root(str(root))
    assert again is first
    assert gtk_app.recent_roots()[0] == str(root)


def _port_of(window):
    return {v.key: v.value for v in window._evaluation.values}["port"]


@pytest.mark.parametrize("targets", [
    ("admin@web:22", "admin@web:2222", "admin@web"),
    ("admin@web:2222", "admin@web:22", "admin@web"),
    ("admin@web", "admin@web:2222", "admin@web:22"),
])
def test_each_port_has_its_own_answer(gtk_app, tmp_path, open_root, pump, wait, targets):
    """An answer had for one port is never shown for another (#11), and
    an answer kept for a port is shown again when it is asked once more."""
    root = tmp_path / "config"
    root.write_text("Host web\n    Port 2000\n")
    window = open_root(root)
    window.show_page("effective")
    expected = {"admin@web:22": "22", "admin@web:2222": "2222", "admin@web": "2000"}
    for target in targets + targets:            # the second round: from the cache
        window.check_host(target)
        # This question's answer: the window's first one (web, no user) has
        # the same port as admin@web, and would satisfy a wait on the port.
        assert wait(lambda: window._answer_ready() and window._evaluation is not None
                    and window._evaluation.evaluated
                    and _port_of(window) == expected[target]), target
        pump(0.2)
        assert _port_of(window) == expected[target], target
        window.effective.fill()
        label = window.effective.command.get_label()
        port = target.partition(":")[2]
        assert label.endswith(f"-G -l admin -p {port} web" if port else "-G -l admin web"), label


def test_a_late_answer_does_not_overwrite_a_newer_target(gtk_app, tmp_path, open_root, pump, wait):
    root = tmp_path / "config"
    root.write_text("Host web\n    Port 2000\n")
    window = open_root(root)
    window.check_host("web:2222")
    window.check_host("web:3333")            # asked before the first answer came
    assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated
                and _port_of(window) == "3333")
    pump(1.0)
    assert _port_of(window) == "3333"


# -- #16: trusted commands run only for an answer the user asked for ---------------

def _counter_config(tmp_path):
    count = tmp_path / "count"
    command = f"echo . >> {count}"
    root = tmp_path / "config"
    root.write_text(
        f'Match exec "{command}"\n    User viaexec\n'
        "Host web\n    Port 2201\nHost a\nHost b\nHost *.prod\n    Port 2202\n"
    )
    return root, command, lambda: len(count.read_text().splitlines()) if count.exists() else 0


def _open_trusted(open_root, root, command, pump, wait):
    window = open_root(root)
    window._client.trust_commands([command])
    window.trust_changed()
    pump(1.5)                                   # opening, prefetch, its answer
    return window


def _edit(window):
    block = next(b for b in window.editor.blocks if b.patterns.strip() == "web")
    window.editor.set_option(block.options[0].uid, "value", "2299")
    window.editor.commit_typing()
    window._after_typing(True)


@pytest.mark.skipif(__import__("os").name == "nt", reason="sh redirection")
def test_trusted_commands_run_only_for_an_answer_asked_for(gtk_app, tmp_path, open_root,
                                                            pump, wait):
    root, command, runs = _counter_config(tmp_path)
    window = _open_trusted(open_root, root, command, pump, wait)
    # Opening, trust changing, the prefetch of every host: nothing ran.
    assert runs() == 0
    assert window._evaluation is None or window._evaluation.blocked_exec

    # Asked for (a host typed): runs, and the answer is OpenSSH's.
    window.check_host("web")
    assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated)
    asked = runs()
    assert asked > 0
    values = {v.key: v.value for v in window._evaluation.values}
    assert values["user"] == "viaexec"

    # Typing (debounced) and structure edits: nothing runs; the answer
    # says commands were not run, and Run runs them once.
    _edit(window)
    assert wait(lambda: window._evaluation is not None and window._evaluation.blocked_exec)
    pump(1.5)
    assert runs() == asked
    assert window.banner.get_revealed() and window.banner.get_button_label()
    window._on_answer_banner_button()
    assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated)
    assert runs() > asked
    asked = runs()

    # The search and the Raw view's cursor select blocks: nothing runs.
    pattern = next(b for b in window.editor.blocks if b.patterns.strip() == "*.prod")
    window.check_host("")
    window.select_block(pattern.uid)
    pump(1.5)
    assert runs() == asked
    # A block picked: its answer runs them (the pattern's sample hosts).
    window.select_block(window.editor.blocks[1].uid)
    window.block_picked(pattern.uid)
    assert wait(lambda: window._related is not None)   # every sample host asked
    assert runs() > asked
    pump(1.0)
    asked = runs()

    # Trust taken back: nothing runs, even for an answer asked for.
    window._client.forget_trust()
    window.trust_changed()
    window.check_host("a")
    assert wait(lambda: window._evaluation is not None and window._evaluation.pending_exec)
    pump(1.0)
    assert runs() == asked


# -- #15: what a save says when OpenSSH could not check -----------------------------

def _respond(window, wait, response):
    assert wait(lambda: window._save_alert is not None)
    alert = window._save_alert
    alert.emit("response", response)
    alert.force_close()


def _saved(root, wait, text):
    return wait(lambda: text in root.read_text(), 10)


@pytest.mark.skipif(__import__("os").name == "nt", reason="sh redirection")
@pytest.mark.parametrize("response", ["cancel", "save", "run"])
def test_a_save_that_needs_trusted_commands_asks(gtk_app, tmp_path, open_root, pump, wait,
                                                  response):
    root, command, runs = _counter_config(tmp_path)
    window = _open_trusted(open_root, root, command, pump, wait)
    _edit(window)
    pump(1.0)
    window.save()
    assert wait(lambda: window._save_alert is not None)
    assert "Match exec" in window._save_alert.get_body()
    assert window._save_alert.has_response("run")
    assert runs() == 0                       # not run merely to save
    _respond(window, wait, response)
    if response == "cancel":
        pump(1.0)
        assert "2299" not in root.read_text() and window.dirty and runs() == 0
    elif response == "save":
        assert _saved(root, wait, "2299") and runs() == 0
    else:
        assert _saved(root, wait, "2299") and runs() > 0
    assert wait(lambda: not window._saving)


def test_a_save_that_needs_untrusted_commands_says_so(gtk_app, tmp_path, open_root, pump,
                                                       wait):
    marker = tmp_path / "ran"
    root = tmp_path / "config"
    root.write_text(f'Match exec "touch {marker}"\n    User x\nHost web\n    Port 22\n')
    window = open_root(root)
    _edit(window)
    window.save()
    assert wait(lambda: window._save_alert is not None)
    assert not window._save_alert.has_response("run")     # nothing to run unallowed
    assert f"touch {marker}" in window._save_alert.get_body()
    _respond(window, wait, "save")
    assert _saved(root, wait, "2299") and not marker.exists()


def test_a_rejected_configuration_is_not_saved(gtk_app, tmp_path, open_root, pump, wait):
    root = tmp_path / "config"
    root.write_text("Host web\n    Port 22\n")
    window = open_root(root)
    window.editor.replace_text("Host web\n    BogusOption 22\n")
    window._after_structure()
    window.save()
    assert wait(lambda: window._save_alert is not None)
    assert "Rejects" in window._save_alert.get_heading()
    _respond(window, wait, "cancel")
    pump(0.5)
    assert "Bogus" not in root.read_text()


def test_a_save_openssh_could_not_check_is_refused(gtk_app, tmp_path, open_root, pump, wait,
                                                   monkeypatch):
    root = tmp_path / "config"
    root.write_text("Host web\n    Port 22\n")
    window = open_root(root)
    _edit(window)

    def unavailable(*_args, **_kwargs):
        raise OSError("ssh is gone")

    monkeypatch.setattr(window._client, "evaluate_ssh_config_draft", unavailable)
    window.save()
    assert wait(lambda: not window._saving)
    pump(0.5)
    assert "2299" not in root.read_text() and window.dirty


def test_an_edit_during_the_save_check_is_not_lost(gtk_app, tmp_path, open_root, pump, wait,
                                                   monkeypatch):
    """The save writes the text it checked; what was typed meanwhile stays
    in the editor, unsaved."""
    import threading

    root = tmp_path / "config"
    root.write_text("Host web\n    Port 22\n")
    window = open_root(root)
    _edit(window)
    gate = threading.Event()
    real = window._client.evaluate_ssh_config_draft

    def slow(*args, **kwargs):
        gate.wait(10)
        return real(*args, **kwargs)

    monkeypatch.setattr(window._client, "evaluate_ssh_config_draft", slow)
    window.save()
    pump(0.3)
    block = next(b for b in window.editor.blocks if b.patterns.strip() == "web")
    window.editor.set_option(block.options[0].uid, "value", "2333")
    window.editor.commit_typing()
    window._after_typing(True)
    gate.set()
    assert _saved(root, wait, "2299")
    assert wait(lambda: not window._saving)
    assert "2333" in window.editor.text and window.dirty


# -- #14: earlier versions -----------------------------------------------------------

def _set_port(window, port):
    block = next(b for b in window.editor.blocks if b.patterns.strip() == "web")
    window.editor.set_option(block.options[0].uid, "value", port)
    window.editor.commit_typing()
    window._after_structure()


def _save_now(window, wait):
    window.save()
    assert wait(lambda: not window._saving and not window.dirty)


def test_an_earlier_version_comes_back_as_a_draft(gtk_app, tmp_path, open_root, pump, wait):
    root = tmp_path / "config"
    root.write_text("Host web\n    Port 22\n")
    window = open_root(root)
    _set_port(window, "2201")
    _save_now(window, wait)
    _set_port(window, "2202")
    _save_now(window, wait)
    versions = window._client.store.list_backups()
    assert [window._client.store.backup_text(v) for v in versions] == [
        "Host web\n    Port 2201\n", "Host web\n    Port 22\n"]

    dialog = window.show_earlier_versions()
    pump(0.3)
    window.restore_version(window._client.store.backup_text(versions[-1]))
    dialog.close()
    assert window.editor.text == "Host web\n    Port 22\n" and window.dirty
    assert "2202" in root.read_text()                   # nothing written yet
    window.undo()
    assert "2202" in window.editor.text                 # undo brings it back
    window.redo()
    _save_now(window, wait)
    assert root.read_text() == "Host web\n    Port 22\n"
    assert len(window._client.store.list_backups()) == 3   # 2202 kept in turn


def test_versions_are_there_after_a_restart(gtk_app, tmp_path, open_root, pump, wait):
    root = tmp_path / "config"
    root.write_text("Host web\n    Port 22\n")
    window = open_root(root)
    _set_port(window, "2201")
    _save_now(window, wait)
    window._closing = True
    window.destroy()
    pump(0.3)
    again = open_root(root)
    [version] = again._client.store.list_backups()
    assert again._client.store.backup_text(version) == "Host web\n    Port 22\n"


def test_no_backup_no_save(gtk_app, tmp_path, open_root, pump, wait, monkeypatch):
    from sshtune.core.backups import BackupError

    root = tmp_path / "config"
    root.write_text("Host web\n    Port 22\n")
    window = open_root(root)

    def fail(*_args, **_kwargs):
        raise BackupError("no space")

    monkeypatch.setattr(window._client.store.backups, "save", fail)
    _set_port(window, "2201")
    window.save()
    assert wait(lambda: not window._saving)
    assert wait(lambda: window.file_banner.get_revealed())
    assert "backup" in window.file_banner.get_title()
    assert root.read_text() == "Host web\n    Port 22\n" and window.dirty


# -- #17: the Include graph, watched as a whole ------------------------------------

def test_a_new_file_matching_an_include_is_noticed(gtk_app, tmp_path, open_root, pump, wait):
    folder = tmp_path / "config.d"
    folder.mkdir()
    (folder / "a.conf").write_text("Host a\n    Port 2201\n")
    root = tmp_path / "config"
    root.write_text(f"Include {folder}/*.conf\nHost web\n    Port 22\n")
    window = open_root(root)
    window.check_host("b")
    assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated)
    assert len(window._files) == 2
    (folder / "b.conf").write_text("Host b\n    Port 2299\n")
    # The file list and the answer follow, the draft (none) reloaded.
    assert wait(lambda: len(window._files) == 3, 6)
    assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated
                and {v.key: v.value for v in window._evaluation.values}["port"] == "2299", 6)


def test_a_new_matching_file_keeps_a_draft_and_updates_the_answer(gtk_app, tmp_path,
                                                                  open_root, pump, wait):
    folder = tmp_path / "config.d"
    folder.mkdir()
    root = tmp_path / "config"
    root.write_text(f"Include {folder}/*.conf\nHost web\n    Port 22\n")
    window = open_root(root)
    _set_port(window, "2201")                     # a draft: not thrown away
    window.check_host("b")
    assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated)
    (folder / "b.conf").write_text("Host b\n    Port 2299\n")
    assert wait(lambda: window.file_banner.get_revealed(), 6)
    assert "2201" in window.editor.text and window.dirty
    assert wait(lambda: len(window._files) == 2, 6)
    assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated
                and {v.key: v.value for v in window._evaluation.values}["port"] == "2299", 6)


def test_a_new_folder_an_include_names_is_watched(gtk_app, tmp_path, open_root, pump, wait):
    """The Include names a folder that does not exist yet."""
    folder = tmp_path / "later.d"
    root = tmp_path / "config"
    root.write_text(f"Include {folder}/*.conf\nHost web\n    Port 22\n")
    window = open_root(root)
    folder.mkdir()
    pump(1.0)
    (folder / "b.conf").write_text("Host b\n    Port 2299\n")
    assert wait(lambda: len(window._files) == 2, 6)


# -- #10: the window is never narrower than what it shows ---------------------------

def _widest(widget, limit):
    """The innermost widgets that alone need more than *limit* pixels, with
    their text: what to fix when a page is too wide."""
    from gi.repository import Gtk

    found = []
    child = widget.get_first_child()
    while child is not None:
        if child.get_mapped():                  # on screen: not a hidden page
            found += _widest(child, limit)
        child = child.get_next_sibling()
    if found:
        return found
    try:
        needed = widget.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
    except Exception:
        return []
    if needed <= limit:
        return []
    parts = []                              # side by side, each narrower
    child = widget.get_first_child()
    while child is not None:
        if child.get_mapped():
            try:
                width = child.measure(Gtk.Orientation.HORIZONTAL, -1)[0]
            except Exception:
                width = -1
            parts.append((type(child).__name__, child.get_name(), width, _text_in(child)))
        child = child.get_next_sibling()
    return [(type(widget).__name__, widget.get_name(), needed, _text_in(widget), parts)]


def _text_in(widget, depth=0):
    """The first text shown in *widget* or under it."""
    for getter in ("get_label", "get_text", "get_title", "get_tooltip_text"):
        if hasattr(widget, getter):
            try:
                text = getattr(widget, getter)()
            except TypeError:
                text = None
            if text:
                return text[:80]
    if depth < 6:
        child = widget.get_first_child()
        while child is not None:
            if child.get_mapped():
                text = _text_in(child, depth + 1)
                if text:
                    return text
            child = child.get_next_sibling()
    return ""


def test_no_page_needs_more_width_than_the_window_allows(gtk_app, tmp_path, open_root,
                                                         pump, wait):
    from gi.repository import Gtk

    from sshtune.gtk import advanced_config_window as acw

    root = tmp_path / "config"
    root.write_text(
        'Match exec "true"\n    User x\n'               # the banner, waiting for consent
        "Host web web-two.example.com\n    HostName very-long-host-name.example.internal\n"
        "    User deploy\n    Port 2222\n"
        "    IdentityFile ~/.ssh/a-rather-long-key-file-name-for-a-test_ed25519\n"
        "    ProxyJump bastion-one.example.com,bastion-two.example.com\n"
        "Host *\n    ServerAliveInterval 30\n"
    )
    window = open_root(root)
    window.check_host("web")
    assert wait(lambda: window.banner.get_revealed(), 5)
    pump(0.5)
    minimum = acw._MIN_WIDTH
    assert window.get_size_request()[0] == minimum
    if window.is_maximized():
        window.unmaximize()
    window.set_default_size(minimum, 700)
    # The narrow layout applies once the window is that narrow: wait for it,
    # and say so if this platform's window never shrinks.
    if not wait(lambda: window.get_width() <= minimum, 2):
        # GTK's Windows backend takes a new default size only when the
        # window is shown (the runner kept it 1024 px wide): show it again.
        window.set_visible(False)
        pump(0.2)
        window.set_default_size(minimum, 700)
        window.present()
    assert wait(lambda: window.get_width() <= minimum, 5), (
        f"asked for {minimum} px, the window stays {window.get_width()} px wide "
        f"(maximized: {window.is_maximized()})"
    )
    pump(0.5)
    for block in window.editor.blocks:
        window.select_block(block.uid)
        for page in ("structured", "effective", "raw"):
            window.show_page(page)
            pump(0.3)
            needed = window.get_content().measure(Gtk.Orientation.HORIZONTAL, -1)[0]
            if needed > minimum:                    # in full: pytest cuts a long repr
                import pprint
                pytest.fail(f"{page} page of {block.patterns!r} needs {needed} px:\n"
                            + pprint.pformat(_widest(window.get_content(), minimum), width=120))
    window.set_default_size(300, 700)                # asked narrower: not given
    pump(0.6)
    content = window.get_content()
    assert content.get_width() >= content.measure(Gtk.Orientation.HORIZONTAL, -1)[0]


# -- #18: a host the user pins stays, whatever is navigated -------------------------

def _pin_config(tmp_path):
    inc = tmp_path / "inc.conf"
    inc.write_text("Host other\n    Port 2203\n")
    root = tmp_path / "config"
    root.write_text(
        f"Include {inc}\nHost web\n    Port 2201\nHost db\n    Port 2202\n"
        "Host *\n    ServerAliveInterval 30\n"
    )
    return root, inc


def _block(window, patterns):
    return next(b for b in window.editor.blocks if b.patterns.strip() == patterns)


def _navigate_everywhere(window, inc, pump, wait):
    """Every way the window moves: a block picked, the search, the Raw
    view's cursor, a source followed, Back and Forward, another file."""
    seen = []
    window.block_picked(_block(window, "web").uid)
    seen.append(("picked", window.target_text()))
    window.target_entry.set_text("web")
    pump(0.3)
    seen.append(("search", window.target_text()))
    window.target_entry.set_text("")
    pump(0.3)
    window.select_block(_block(window, "*").uid)             # the Raw view's cursor
    seen.append(("raw", window.target_text()))
    window.reveal_line(window.editor.lines.headers[_block(window, "web").uid])
    pump(0.3)
    seen.append(("source", window.target_text()))
    window.go_back()
    pump(0.3)
    seen.append(("back", window.target_text()))
    window.go_forward()
    pump(0.3)
    seen.append(("forward", window.target_text()))
    window.open_file(str(inc))
    assert wait(lambda: window._file == str(inc))
    seen.append(("file", window.target_text()))
    window.open_file("")
    assert wait(lambda: window._file == "")
    return seen


def test_a_pinned_host_stays_whatever_is_navigated(gtk_app, tmp_path, open_root, pump, wait):
    from gi.repository import Gtk

    root, inc = _pin_config(tmp_path)
    window = open_root(root)
    window.check_host("db")
    assert window.pin_bar.get_reveal_child() and "db" in window.pin_label.get_label()
    assert window.effective.host_entry.get_icon_name(Gtk.EntryIconPosition.SECONDARY)
    seen = _navigate_everywhere(window, inc, pump, wait)
    assert all(host == "db" for _how, host in seen), seen
    assert window._pin_explicit and window.pin_bar.get_reveal_child()
    assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated
                and {v.key: v.value for v in window._evaluation.values}["port"] == "2202")

    # Unpin: the selected block says again.
    window.block_picked(_block(window, "web").uid)
    window.unpin()
    assert window.target_text() == "web" and not window.pin_bar.get_reveal_child()
    assert not window.effective.host_entry.get_icon_name(Gtk.EntryIconPosition.SECONDARY)


def test_without_a_pin_the_selection_decides(gtk_app, tmp_path, open_root, pump, wait):
    root, inc = _pin_config(tmp_path)
    window = open_root(root)
    window.block_picked(_block(window, "db").uid)
    assert window.target_text() == "db" and not window.pin_bar.get_reveal_child()
    seen = dict(_navigate_everywhere(window, inc, pump, wait))
    assert seen["picked"] == "web" and seen["search"] == "web"
    assert not window._pin_explicit and not window.pin_bar.get_reveal_child()
    # A host the window kept itself (a source followed) gives way to a block picked.
    window.reveal_line(window.editor.lines.headers[_block(window, "web").uid])
    window.block_picked(_block(window, "db").uid)
    assert window.target_text() == "db"


# -- #7: roots that cannot be read are never written over --------------------------

@pytest.mark.parametrize("kind", ["folder", "unreadable", "not_utf8", "unreadable_include"])
def test_a_root_that_cannot_be_read_is_never_saved_over(gtk_app, tmp_path, pump, wait, kind):
    import os

    if kind.startswith("unreadable") and (os.name == "nt" or os.geteuid() == 0):
        pytest.skip("POSIX modes, not root")
    root = tmp_path / "config"
    inc = tmp_path / "inc.conf"
    if kind == "folder":
        root.mkdir()
    elif kind == "unreadable":
        root.write_text("Host a\n")
        root.chmod(0)
    elif kind == "not_utf8":
        root.write_bytes(b"Host \xff\xfe\n")
    else:
        inc.write_text("Host b\n")
        inc.chmod(0)
        root.write_text(f"Include {inc}\nHost a\n")
    try:
        window = gtk_app.open_root(str(root))
        assert wait(lambda: window.file_banner.get_revealed(), 5)
        assert not window._loaded and not window.save_button.get_sensitive()
        window.save()                                   # asked anyway: nothing
        pump(0.5)
    finally:
        for path in (root, inc):
            if path.exists() and not path.is_dir():
                path.chmod(0o600)
    if kind == "not_utf8":
        assert root.read_bytes() == b"Host \xff\xfe\n"
    elif kind != "folder":
        assert root.read_text().endswith("Host a\n")


def test_a_missing_root_opens_empty_and_is_created_private(gtk_app, tmp_path, pump, wait):
    import os
    import stat as st

    root = tmp_path / "new" / "config"
    window = gtk_app.open_root(str(root))
    assert wait(lambda: window._loaded) and window.editor.text == ""
    window.editor.replace_text("Host web\n    Port 2201\n")
    window._after_structure()
    window.save()
    assert wait(lambda: root.exists() and not window._saving and not window.dirty)
    assert root.read_text() == "Host web\n    Port 2201\n"
    if os.name != "nt":
        assert st.S_IMODE(os.stat(root).st_mode) == 0o600


# -- a host named on screen opens the Test Terminal ---------------------------------

def test_a_named_host_opens_the_test_terminal(gtk_app, tmp_path, open_root, pump, wait,
                                              monkeypatch):
    root = tmp_path / "config"
    root.write_text("Host web db\n    Port 22\n\nHost *.lan\n    User me\n\nHost box.lan\n")
    window = open_root(root)
    opened = []
    monkeypatch.setattr(window, "can_open_terminal", lambda: True)
    monkeypatch.setattr(window, "start_test", lambda mode, host="": opened.append((mode, host)))

    # The title card of a Host block: each name a link to the terminal.
    window.block_picked(_block(window, "web db").uid)
    title = window.structured.head_title
    assert wait(lambda: 'href="db"' in title.get_label())
    title.emit("activate-link", "db")
    assert opened == [("terminal", "db")]

    # A pattern block names no host to connect to: its title is plain.
    window.block_picked(_block(window, "*.lan").uid)
    assert wait(lambda: title.get_label() == "*.lan")

    # Its Applies To chips: a right click offers the terminal.
    chips = window.structured.applies_chips
    assert wait(lambda: any(getattr(c, "get_label", lambda: "")() == "box.lan"
                            for c in _children(chips)))
    chip = next(c for c in _children(chips) if c.get_label() == "box.lan")
    menu = window.structured._show_host_menu(chip, "box.lan")
    first = menu.get_child().get_first_child()
    first.emit("clicked")
    assert opened[-1] == ("terminal", "box.lan")


def _children(widget):
    child = widget.get_first_child()
    while child is not None:
        yield child
        child = child.get_next_sibling()
