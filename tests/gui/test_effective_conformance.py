"""The Effective page tells what OpenSSH does, as the window shows it.

The other conformance suites check sshtune's answer; this one checks the
page that shows it, row by row, against OpenSSH asked directly about the
saved file (``ssh -G -F``), with nothing of sshtune in between:

* the value a row shows is what ``ssh -G`` prints for the option;
* a row naming a line (of the file, or of an included one) names a line
  that moves the value when it is altered (:mod:`_openssh_oracle`);
* a row saying "OpenSSH default" shows OpenSSH's built-in value;
* a visible row's labels are its item's.

Run with scripts/run-gui-tests.sh.
"""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "conformance"))

from _openssh_oracle import (  # noqa: E402
    as_pairs, check_claims, describe, values_of, wrong_claims,
)


@pytest.fixture
def open_root(gtk_app, wait):
    def open_(root):
        window = gtk_app.open_root(str(root))
        assert wait(lambda: window._loaded)
        return window
    return open_


def _ssh_g(config, host):
    return subprocess.run(["ssh", "-F", str(config), "-G", host], capture_output=True,
                          text=True, stdin=subprocess.DEVNULL, timeout=30)


def _shown_for(window, host, pump, wait):
    """The Effective page's items for *host*, once its answer is shown."""
    window.check_host(host)

    def answered():
        answer = getattr(window.effective, "_answer", None)
        return (window._answer_ready() and answer is not None and answer.host == host
                and answer.answered)

    assert wait(answered), f"no answer for {host}"
    pump(0.3)
    window.effective.fill()
    pump(0.2)
    return [item for item in window.effective._items.values() if item.present]


def _check_page(window, root, host, pump, wait, tmp_path):
    from sshtune.gtk.advanced_config_effective_view import DEFAULT

    items = _shown_for(window, host, pump, wait)
    assert items, f"the page lists nothing for {host}"
    if root.read_text() != window.editor.text:           # the draft, saved
        root.write_text(window.editor.text)
    launched = _ssh_g(root, host)
    assert launched.returncode == 0, launched.stderr
    pairs = as_pairs(launched.stdout)
    empty = tmp_path / "empty_config"
    empty.write_text("")
    builtin = as_pairs(_ssh_g(empty, host).stdout)

    problems = []
    shown_keys = {item.key for item in items}
    missing = sorted({key for key, _ in pairs} - shown_keys)
    if missing:
        problems.append(f"options ssh -G prints that the page does not list: {missing}")
    claims = []
    for item in items:
        expected = values_of(pairs, item.key)
        if item.values.split("\n") != expected:
            problems.append(f"{item.key}: the page shows {item.values!r}, ssh -G {expected}")
        if item.cell is not None and item.cell.value.get_label() != (item.values or "—"):
            problems.append(f"{item.key}: the row shows {item.cell.value.get_label()!r}")
        if item.kind == DEFAULT and item.values.split("\n") != values_of(builtin, item.key):
            problems.append(f"{item.key}: shown as OpenSSH's default {item.values!r}, "
                            f"which is {values_of(builtin, item.key)}")
        if item.file and item.file_line:
            claims.append((item.file, item.file_line, "source", item.key))
        elif item.line:
            claims.append((str(root), item.line, "source", item.key))
    checks = check_claims(claims, pairs, lambda: _ssh_g(root, host))
    problems += [describe(check) for check in wrong_claims(checks)]
    assert not problems, f"{host}:\n" + "\n".join(problems)
    return items


CONFIG = """\
Host web1
    Port 2201
    SetEnv A=1
    IdentityFile ~/.ssh/id_web
    SendEnv WEB_*

Host web*
    Port 2202
    User deploy
    SetEnv B=2
    IdentityFile ~/.ssh/id_all
    ProxyJump none

Include {included}

Host *
    ProxyCommand nc %h %p
    ServerAliveInterval 30
    SendEnv LANG
"""
INCLUDED = """\
Match host db*
    KbdInteractiveAuthentication yes
    User dba

Host *
    Compression yes
    ConnectTimeout 9
"""


def _write(tmp_path):
    included = tmp_path / "included.conf"
    included.write_text(INCLUDED)
    included.chmod(0o600)
    root = tmp_path / "config"
    root.write_text(CONFIG.format(included=included))
    root.chmod(0o600)
    return root


@pytest.mark.parametrize("host", ["web1", "web2", "db1", "other"])
def test_the_page_shows_what_openssh_does(gtk_app, tmp_path, open_root, pump, wait, host):
    root = _write(tmp_path)
    window = open_root(root)
    window.show_page("effective")
    _check_page(window, root, host, pump, wait, tmp_path)


def test_the_page_shows_what_openssh_will_do_after_an_edit(gtk_app, tmp_path, open_root,
                                                          pump, wait):
    """An unsaved edit: the page answers for the draft, and the draft,
    once saved, is what OpenSSH reads."""
    root = _write(tmp_path)
    window = open_root(root)
    window.show_page("effective")
    first = _check_page(window, root, "web1", pump, wait, tmp_path)
    assert {i.key: i.values for i in first}["port"] == "2201"

    # Move "Host web*" above "Host web1": its Port now comes first.
    blocks = window.editor.blocks
    web_star = next(b for b in blocks if b.patterns.strip() == "web*")
    window.editor.move_block(web_star.uid, 0)
    window.editor.commit_typing()
    window._after_structure()
    assert window.dirty
    window.check_host("other")              # a new question, then back
    assert wait(lambda: window._answer_ready())
    after = _check_page(window, root, "web1", pump, wait, tmp_path)
    shown = {i.key: i.values for i in after}
    assert shown["port"] == "2202"
    assert shown["setenv"] == "B=2"
