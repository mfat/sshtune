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
        assert wait(lambda: window._evaluation is not None and window._evaluation.evaluated
                    and _port_of(window) == expected[target]), target
        assert window._answer_ready()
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
