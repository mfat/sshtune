"""Every option the installed OpenSSH knows, checked against OpenSSH.

The list is not written here: it is what this ``ssh`` accepts. Candidate
names are read from the ``ssh`` program itself (its keyword table is plain
text in the binary) and from ``man ssh_config``; a name is an option when
``ssh -G -o name=...`` does not answer "Bad configuration option". So each
OpenSSH version, and each distribution's patches (Ubuntu's GSSAPI ones),
is tested on its own list, old spellings and retired options included.

For each option, two values are found the same way: candidates are tried
until two that OpenSSH accepts print differently in ``ssh -G``. That also
tells, from OpenSSH's answer, which keys an option prints under (an old
spelling prints under the current name) and which options it accepts but
ignores.

Then every option goes through:

* **two blocks**: its value in ``Host web1`` and another in ``Host *``;
* **every place**: a global line, a ``Match`` block, an included file;
* **its other spellings**: each old name against the current one;
* **the editor**: changing the value rewrites that one line, and undo
  gives back the text;
* **ignored**: a line OpenSSH says (with -v) it ignores is shown ignored,
  and no other.

and for each, as in the corpus (``test_draft_parity.py``): the draft's
values are ``ssh -G``'s for the saved text, and every line the evaluation
names is the one OpenSSH uses (:mod:`_openssh_oracle`).

Options that are structure, not settings (Host, Match, Include,
IgnoreUnknown), are covered by the corpus. An option for which no two
values are found fails the run: the candidates below need one more.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from functools import lru_cache
from pathlib import Path

import pytest

from _openssh_oracle import as_pairs, check_claims, claims_of, describe, wrong_claims
from sshtune.core.advanced_config_model import DraftEditor
from sshtune.core.ssh_config_draft import DraftContext, evaluate_draft
from sshtune.models import EvaluateSshConfigDraftRequest

SSH = shutil.which("ssh")
pytestmark = [
    pytest.mark.skipif(SSH is None, reason="needs the OpenSSH client"),
    pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes"),
]
STRUCTURE = {"host", "match", "include", "ignoreunknown"}


def _hosts(name):
    host = _discovered()[name].get("host", "web1")
    return (host, "other") if host == "web1" else (host,)


def _algorithms(kind):
    out = subprocess.run([SSH, "-Q", kind], capture_output=True, text=True).stdout.split()
    return [*out[:2], ",".join(out[:2])] if out else []


#: Candidate values by what OpenSSH answers to the value "x".
_ENUM = ["yes", "no", "ask", "confirm", "auto", "autoask", "always", "never", "force",
         "inet", "inet6", "any", "true", "false", "local", "remote", "none", "default",
         "subsystem", "ethernet", "point-to-point", "interval:20", "md5", "sha256"]
_WORDS = ["alpha.example.com", "beta.example.com", "~/.ssh/a", "~/.ssh/b",
          "cmd-a", "cmd-b", "A=1", "B=2", "publickey", "password", "bsdauth", "pam",
          "~", "^A", "kex.c:*:1000", "packet.c:*"]
_POOLS = [
    ("integer value invalid", ["2", "3", "2048", "3072"]),
    ("invalid time value", ["10", "20", "5m", "1h"]),
    ("permitremoteopen", ["any", "localhost:80", "localhost:81"]),
    ("Bad port", ["2222", "2223"]),
    ("Missing target", ["8080 localhost:80", "8081 localhost:81"]),
    ("Bad forwarding", ["1080", "1081", "8080 localhost:80", "8081 localhost:81"]),
    ("Invalid SetEnv", ["A=1", "B=2"]),
    ("channel timeout", ["session=5m", "global=10m"]),
    ("IPQoS", ["af21", "cs1", "lowdelay", "throughput"]),
    ("log level", ["ERROR", "VERBOSE", "DEBUG3"]),
    ("log facility", ["DAEMON", "LOCAL0", "LOCAL7"]),
    ("hash algorithm", ["md5", "sha256"]),
    ("Bad mask", ["0177", "0077"]),
    ("tun device", ["any:any", "1:2"]),
    ("Bad number", ["1G", "2G", "1G 1h"]),
    ("ControlPersist", ["yes", "10m", "no"]),
    ("permitted CNAME", ["*.a.example:*.b.example", "*.c.example:*.d.example"]),
    ("RefuseConnection", ["cmd-a", "cmd-b"]),
    ("cipher spec", None),
    ("MAC spec", None),
    ("KEX algorithm", None),
    ("key types", None),
]
_ALGORITHM_KIND = {"cipher spec": ("cipher",), "MAC spec": ("mac",),
                   "KEX algorithm": ("kex", "kex-gss"), "key types": ("key-sig", "sig")}


def _g(*args, host="web1"):
    return subprocess.run([SSH, "-G", "-F", "/dev/null", *args, host], capture_output=True,
                          text=True, stdin=subprocess.DEVNULL, timeout=30)


def _outcome(name, value, host):
    """What OpenSSH makes of *name value*: its printed lines, or why it
    refuses to go on with a value it accepts (RefuseConnection, a fork
    without a command); None when it rejects the value itself."""
    answer = _g("-o", f"{name}={value}", host=host)
    if answer.returncode == 0:
        return frozenset(map(tuple, as_pairs(answer.stdout)))
    error = answer.stderr.strip()
    rejected = re.search(r"line \d+:", error) and f"{name}:" not in error.lower()
    return None if rejected else ("refused", error)


def _candidates(message):
    for needle, pool in _POOLS:
        if needle.lower() in message.lower():
            if pool is not None:
                return pool
            return [v for kind in _ALGORITHM_KIND[needle] for v in _algorithms(kind)]
    if "unsupported option" in message.lower() or "unsupported argument" in message.lower():
        return _ENUM
    return _WORDS + _ENUM


def _names():
    """Option names this ssh accepts, from its binary and its manual."""
    words = set(re.findall(rb"(?<=\x00)([a-z][a-z0-9]{2,40})(?=\x00)", Path(SSH).read_bytes()))
    names = {w.decode() for w in words}
    try:
        man = subprocess.run(["man", "ssh_config"], capture_output=True, text=True).stdout
    except OSError:
        man = ""                                    # no man here: the binary is enough
    names |= {m.lower() for m in re.findall(r"^ {7}([A-Z][A-Za-z0-9]+)(?: {2,}|$)",
                                            re.sub(r".\x08", "", man), re.MULTILINE)}
    found = []
    for name in sorted(names):
        error = _g("-o", f"{name}=x").stderr
        if "bad configuration option" not in error.lower():
            found.append((name, error))
    return found


@lru_cache(maxsize=None)
def _discovered():
    """``{option: {"values": [a, b], "keys": [...], "ignored": bool}}``, cached
    per OpenSSH build."""
    version = subprocess.run([SSH, "-V"], capture_output=True, text=True).stderr.strip()
    stamp = f"2|{version}|{Path(SSH).stat().st_size}"
    cache = Path(tempfile.gettempdir()) / "sshtune-options-cache.json"
    try:
        cached = json.loads(cache.read_text())
        if cached.get("stamp") == stamp:
            return cached["options"]
    except (OSError, ValueError):
        pass
    baseline = frozenset(map(tuple, as_pairs(_g().stdout)))
    options = {}
    for name, error in _names():
        if name in STRUCTURE:
            continue
        for host in ("web1", "localhost"):          # some options look the name up
            seen = {}                               # outcome -> value
            for value in _candidates(error):
                outcome = _outcome(name, value, host)
                if outcome is not None and outcome not in seen:
                    seen[outcome] = value
                if len(seen) == 2:
                    break
            if not any(isinstance(o, tuple) and "resolve hostname" in o[1] for o in seen):
                break
        info = {"values": list(seen.values()), "keys": [], "ignored": False, "host": host}
        if len(seen) == 2:
            first, second = seen
            if isinstance(first, frozenset) and isinstance(second, frozenset):
                info["keys"] = sorted({k for k, _ in first ^ second})
        elif seen and all(o == baseline for o in seen):
            info["ignored"] = True
        options[name] = info
    try:
        cache.write_text(json.dumps({"stamp": stamp, "options": options}))
    except OSError:
        pass
    return options


def _options():
    return sorted(_discovered()) if SSH else []


def _printed_as():
    return {name: info["keys"][0] for name, info in _discovered().items()
            if len(info["keys"]) == 1}


def _check(text, folder: Path, host: str, where: str):
    """The draft *text* of a root in *folder* (launched with -F), against
    ``ssh -G`` once it is saved."""
    root = folder / "config"
    root.write_text("")
    root.chmod(0o600)
    evaluation = evaluate_draft(EvaluateSshConfigDraftRequest(text=text, host=host),
                                DraftContext(str(root)), execute=True)
    root.write_text(text)

    def ask():
        return subprocess.run([SSH, "-F", str(root), "-G", host], capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=30)

    launched = ask()
    where = f"{where}, ssh -G {host}, of:\n{text}"
    if launched.returncode != 0:
        assert evaluation.errors, f"{where}\nOpenSSH refuses it, sshtune does not"
        return
    assert not evaluation.errors, f"{where}\nsshtune: {evaluation.errors}"
    pairs = as_pairs(launched.stdout)
    assert [[v.key, v.value] for v in evaluation.values] == pairs, where
    checks = check_claims(claims_of(evaluation, str(root)), pairs, ask, _printed_as(),
                          {n: i["values"] for n, i in _discovered().items()
                           if len(i["values"]) == 2})
    wrong = wrong_claims(checks)
    assert not wrong, where + "\n" + "\n".join(describe(c) for c in wrong)


def test_every_option_has_values():
    """Each option OpenSSH acts on has two values here that it prints
    differently: else it is not really tested."""
    missing = [name for name, info in _discovered().items()
               if not info["ignored"] and len(info["values"]) < 2]
    assert not missing, f"no two values found for: {missing} (add candidates)"
    assert len(_discovered()) > 60, "too few options found: the discovery is broken"


@pytest.mark.parametrize("name", _options())
def test_option_in_two_blocks(name, tmp_path):
    info = _discovered()[name]
    a, b = (info["values"] + ["x", "y"])[:2]
    own = _hosts(name)[0]
    text = f"Host {own}\n    {name} {a}\n\nHost *\n    {name} {b}\n"
    for host in _hosts(name):
        _check(text, tmp_path, host, f"{name} in two blocks")


@pytest.mark.parametrize("name", _options())
def test_an_option_openssh_ignores_is_shown_ignored(name, tmp_path):
    """Where OpenSSH says (with -v) that it ignores a line, so does sshtune;
    where it says nothing, sshtune does not claim it either."""
    info = _discovered()[name]
    value = (info["values"] + ["yes"])[0]
    text = f"Host web1\n    {name} {value}\n"
    root = tmp_path / "config"
    root.write_text(text)
    root.chmod(0o600)
    said = subprocess.run([SSH, "-v", "-F", str(root), "-G", "web1"], capture_output=True,
                          text=True, stdin=subprocess.DEVNULL, timeout=30).stderr
    openssh_ignores = re.search(r'line 2: (Deprecated|Unsupported) option "', said) is not None
    root.write_text("")
    evaluation = evaluate_draft(EvaluateSshConfigDraftRequest(text=text, host="web1"),
                                DraftContext(str(root)), execute=True)
    if not evaluation.evaluated:
        pytest.skip(f"OpenSSH refuses {name} {value}: {evaluation.errors}")
    state = {line.line: line.state.value for line in evaluation.lines}.get(2)
    assert (state == "ignored") == openssh_ignores, (name, state, said[-300:])


@pytest.mark.parametrize("name", _options())
def test_option_in_every_place(name, tmp_path):
    info = _discovered()[name]
    if info["ignored"]:
        pytest.skip(f"this OpenSSH accepts {name} and ignores it")
    a, b = info["values"][:2]
    own = _hosts(name)[0]
    included = tmp_path / "included.conf"
    included.write_text(f"Host *\n    {name} {a}\n")
    included.chmod(0o600)
    for text in (
        f"{name} {b}\n\nMatch host {own}\n    {name} {a}\n",
        f"Match host {own}\n    {name} {a}\n\nInclude {included}\n\nHost *\n    {name} {b}\n",
        f"Include {included}\n\n{name} {b}\n",
    ):
        for host in _hosts(name):
            _check(text, tmp_path, host, f"{name} in every place")


def _spellings():
    groups = {}
    for name, info in _discovered().items() if SSH else ():
        if info["keys"] and not info["ignored"]:
            groups.setdefault(tuple(info["keys"]), []).append(name)
    return sorted((x, y) for names in groups.values() if len(names) > 1
                  for x in names for y in names if x != y)


@pytest.mark.parametrize("first, second", _spellings())
def test_two_spellings_of_one_option(first, second, tmp_path):
    """OpenSSH reads an old spelling as the option itself: the first line,
    whichever it is spelled, is the one used."""
    a = _discovered()[first]["values"][0]
    b = _discovered()[second]["values"][1]
    own = _hosts(first)[0]
    text = f"Host {own}\n    {first} {a}\n\nHost *\n    {second} {b}\n"
    for host in _hosts(first):
        _check(text, tmp_path, host, f"{first} then {second}")


@pytest.mark.parametrize("name", _options())
def test_option_edited_in_the_editor(name):
    info = _discovered()[name]
    a, b = (info["values"] + ["x", "y"])[:2]
    text = f"Host web1\n    {name} {a}\n\nHost *\n    {name} {b}\n"
    editor = DraftEditor()
    editor.load(text)
    assert editor.text == text
    option = editor.blocks[0].options[0]
    assert editor.set_option(option.uid, "value", b)
    editor.commit_typing()
    before, after = text.splitlines(), editor.text.splitlines()
    assert len(before) == len(after)
    assert [i for i, (x, y) in enumerate(zip(before, after)) if x != y] == [1], editor.text
    assert after[1].split() == [name, *b.split()]
    while editor.can_undo:
        editor.undo()
    assert editor.text == text
