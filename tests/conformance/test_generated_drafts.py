"""Generated configurations and runs of edits, checked against OpenSSH.

Hypothesis writes a configuration (blocks, patterns, Match criteria,
options that win first and options that add up, Includes of other files,
odd spacing and letter case) and a run of edits a user could make in the
editor (move, switch off, duplicate, delete, convert Host/Match, add, change,
move and delete options, undo, redo). After loading and after every edit,
the editor's text is checked as the corpus cases are
(``test_draft_parity.py``):

* the draft's values are what ``ssh -G`` answers once the text is saved;
* every line the evaluation names is the one OpenSSH uses
  (:mod:`_openssh_oracle`).

At the end, undoing every edit gives back the loaded text.

The configurations are launched with ``-F`` from a private folder and every
Include names a file there by absolute path, so no sandbox is needed and
nothing of the user's ``~/.ssh`` is read.

The ordinary run is a fixed, small sample (``derandomize``): the same
examples every time, so CI cannot fail on a new random find. Set
``SSHTUNE_PROPERTY_EXAMPLES=<n>`` to search *n* fresh examples instead (the
nightly run); a failure Hypothesis finds there is shrunk to a short one and
belongs in ``corpus/`` as a permanent case.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from _openssh_oracle import as_pairs, check_claims, claims_of, describe, wrong_claims
from sshtune.core.advanced_config_model import DraftEditor, Refusal
from sshtune.core.ssh_config_blocks import HOST, MATCH
from sshtune.core.ssh_config_draft import DraftContext, evaluate_draft
from sshtune.models import EvaluateSshConfigDraftRequest

pytestmark = [
    pytest.mark.skipif(shutil.which("ssh") is None, reason="needs the OpenSSH client"),
    pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes"),
]

_SEARCH = int(os.environ.get("SSHTUNE_PROPERTY_EXAMPLES", "0") or 0)
_SETTINGS = settings(
    max_examples=_SEARCH or 12,
    derandomize=not _SEARCH,
    database=None if not _SEARCH else settings.default.database,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large],
)

QUERIES = ({"host": "web1"}, {"host": "alias"}, {"host": "db1", "user": "admin"})
TRUSTED = ("true", "false")

#: Options and values OpenSSH accepts, so a saved file always resolves: one
#: that does not is the editor's fault, not the generator's.
VALUES = {
    "Port": ["2201", "2202", "22"],
    "User": ["alice", "bob", "admin"],
    "Hostname": ["%h.example.com", "alias.example.net"],
    "IdentityFile": ["~/.ssh/id_a", "~/.ssh/id_b"],
    "CertificateFile": ["~/.ssh/a-cert.pub"],
    "SendEnv": ["LANG", "LC_*", "-LC_*"],
    "SetEnv": ["A=1", "B=2 A=3"],
    "ProxyJump": ["jump1", "none", "u@jump2:2222"],
    "ProxyCommand": ["nc %h %p", "none"],
    "LocalForward": ["8080 localhost:80", "8081 localhost:81"],
    "Compression": ["yes", "no"],
    "ForwardAgent": ["yes", "no"],
    "ServerAliveInterval": ["10", "20"],
    "ConnectTimeout": ["5", "7"],
    "LogLevel": ["ERROR", "VERBOSE"],
    "ChallengeResponseAuthentication": ["no"],
    "KbdInteractiveAuthentication": ["yes"],
}
KEYWORDS = sorted(VALUES)
HOST_PATTERNS = ["*", "web*", "web?", "db*", "alias", "web1", "*.example.com", "!web2", "!db*"]
MATCH_CRITERIA = [
    "all", "host web*", "host db*,alias", "!host db*", "originalhost alias",
    "user admin", "!user admin", 'exec "true"', 'exec "false"',
    "host *.example.com", 'host web* exec "true"', "localuser *",
]

option = st.tuples(
    st.sampled_from(KEYWORDS), st.integers(0, 9),
    st.sampled_from([" ", " ", "=", " = ", "\t"]),
    st.sampled_from(["as-is", "as-is", "lower", "upper"]),
)


def _option_line(item, indent):
    keyword, pick, separator, case = item
    value = VALUES[keyword][pick % len(VALUES[keyword])]
    keyword = {"lower": keyword.lower(), "upper": keyword.upper()}.get(case, keyword)
    return f"{indent}{keyword}{separator}{value}\n"


host_header = st.lists(st.sampled_from(HOST_PATTERNS), min_size=1, max_size=3).filter(
    lambda patterns: any(not p.startswith("!") for p in patterns)
).map(lambda patterns: "Host " + " ".join(dict.fromkeys(patterns)))
match_header = st.sampled_from(MATCH_CRITERIA).map(lambda criteria: "Match " + criteria)
block = st.tuples(
    st.one_of(host_header, match_header),
    st.lists(option, min_size=1, max_size=4),
    st.integers(0, 3),          # 0: an Include of a generated file at the top, if any
)
config = st.tuples(
    st.lists(option, max_size=3),                   # global options
    st.lists(block, min_size=1, max_size=5),
    st.lists(st.lists(block, min_size=1, max_size=2), max_size=2),   # included files
)


def _render(spec, folder: Path):
    global_options, blocks, included = spec
    includes = []
    for index, file_blocks in enumerate(included):
        path = folder / f"inc{index}.conf"
        path.write_text("".join(
            header + "\n" + "".join(_option_line(o, "    ") for o in options)
            for header, options, _ in file_blocks
        ))
        path.chmod(0o600)
        includes.append(str(path))
    text = "".join(_option_line(o, "") for o in global_options)
    for number, (header, options, include) in enumerate(blocks):
        text += "\n" + header + "\n"
        if includes and include == 0:
            text += f"    Include {includes[number % len(includes)]}\n"
        text += "".join(_option_line(o, "    ") for o in options)
    if includes:
        text += f"\nInclude {includes[-1]}\n"
    return text


edit = st.tuples(
    st.sampled_from([
        "move", "toggle", "duplicate", "delete", "kind", "add-option",
        "delete-option", "move-option", "value", "key", "undo", "redo",
    ]),
    st.integers(0, 50), st.integers(0, 50), st.integers(0, 50),
)


def _apply(editor: DraftEditor, step) -> str:
    kind, a, b, c = step
    blocks = editor.draft.blocks
    options = [(bl, o) for bl in blocks for o in bl.options]
    if kind == "undo":
        editor.undo()
    elif kind == "redo":
        editor.redo()
    elif not blocks:
        return "nothing"
    elif kind == "move":
        editor.move_block(blocks[a % len(blocks)].uid, b % (len(blocks) + 1))
    elif kind == "toggle":
        editor.toggle_block(blocks[a % len(blocks)].uid)
    elif kind == "duplicate":
        editor.duplicate_block(blocks[a % len(blocks)].uid)
    elif kind == "delete":
        editor.delete_block(blocks[a % len(blocks)].uid)
    elif kind == "kind":
        chosen = blocks[a % len(blocks)]
        if chosen.kind in (HOST, MATCH):
            editor.set_kind(chosen.uid, MATCH if chosen.kind == HOST else HOST)
    elif kind == "add-option":
        keyword = KEYWORDS[b % len(KEYWORDS)]
        editor.add_option(blocks[a % len(blocks)].uid, keyword, VALUES[keyword][c % len(VALUES[keyword])])
    elif not options:
        return "nothing"
    elif kind == "delete-option":
        editor.delete_option(options[a % len(options)][1].uid)
    elif kind == "move-option":
        target = blocks[b % len(blocks)]
        editor.move_option(options[a % len(options)][1].uid, target.uid,
                           c % (len(target.options) + 1))
    elif kind in ("value", "key"):
        _block, chosen = options[a % len(options)]
        spelled = {k.lower(): k for k in VALUES}.get(chosen.key.lower())
        keyword = spelled if kind == "value" and spelled else KEYWORDS[b % len(KEYWORDS)]
        values = VALUES[keyword]
        if keyword != spelled:          # a value fits only its own keyword
            editor.set_option(chosen.uid, "key", keyword)
        editor.set_option(chosen.uid, "value", values[c % len(values)])
    editor.commit_typing()
    return kind


def _check(text: str, root: Path, saved: str, trail: str) -> None:
    """Evaluate *text* as an unsaved draft of *root*, save it, and hold the
    answers against OpenSSH's."""
    def ask(query):
        args = ["ssh", "-F", str(root)]
        if query.get("user"):
            args += ["-l", query["user"]]
        return subprocess.run([*args, "-G", query["host"]], capture_output=True,
                              text=True, stdin=subprocess.DEVNULL, timeout=30)

    evaluations = [
        evaluate_draft(
            EvaluateSshConfigDraftRequest(text=text, host=q["host"], user=q.get("user")),
            DraftContext(str(root)), TRUSTED, execute=True,
        )
        for q in QUERIES
    ]
    root.write_text(text, encoding="utf-8", newline="")
    try:
        for query, evaluation in zip(QUERIES, evaluations):
            where = f"after {trail}, ssh -G for {query}, of:\n{text}"
            launched = ask(query)
            assert launched.returncode == 0, f"{where}\nOpenSSH refuses the text: {launched.stderr}"
            assert evaluation.errors == () and evaluation.pending_exec == (), (
                f"{where}\nsshtune: {evaluation.errors or evaluation.pending_exec}"
            )
            pairs = as_pairs(launched.stdout)
            assert [[v.key, v.value] for v in evaluation.values] == pairs, where
            checks = check_claims(claims_of(evaluation, str(root)), pairs, lambda: ask(query))
            wrong = wrong_claims(checks)
            assert not wrong, where + "\n" + "\n".join(describe(c) for c in wrong)
    finally:
        root.write_text(saved, encoding="utf-8", newline="")


@_SETTINGS
@given(spec=config, steps=st.lists(edit, max_size=3))
def test_generated_configs_and_edits_agree_with_openssh(spec, steps):
    with tempfile.TemporaryDirectory(prefix="sshtune-generated-") as directory:
        folder = Path(directory)
        folder.chmod(0o700)
        text = _render(spec, folder)
        root = folder / "config"
        root.write_text(text, encoding="utf-8")
        root.chmod(0o600)

        editor = DraftEditor()
        editor.load(text)
        assert editor.text == text, "loading changed the text"
        _check(editor.text, root, text, "loading")
        trail = []
        for step in steps:
            result = _apply(editor, step)
            trail.append(f"{result}{step[1:]}" if not isinstance(result, Refusal) else "refused")
            _check(editor.text, root, text, " > ".join(trail))
        while editor.can_undo:
            assert editor.undo()
        assert editor.text == text, "undoing every edit did not give back the loaded text"
