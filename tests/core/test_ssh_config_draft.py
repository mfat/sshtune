"""Draft evaluation: what Advanced Configuration shows is what a launch gets.

The acceptance test runs real OpenSSH twice for the same target: once on the
draft (``evaluate_draft``), once on the configuration after the draft was
saved, the way a launch reads it. Both must give the same effective values.

The default-mode launch passes no ``-F``: OpenSSH reads ``~/.ssh/config``
(found through the password database, not ``$HOME``) and then
``/etc/ssh/ssh_config``. To exercise that for real without touching the
developer's files, the default-mode cases run inside a ``bwrap`` sandbox
that mounts a scratch directory over ``~/.ssh`` and another over
``/etc/ssh``.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest

from sshtune.models import (
    EvaluateSshConfigDraftRequest,
    SshConfigDraftLineState,
)
from sshtune.core.ssh_config_draft import (
    DraftContext,
    evaluate_draft,
    exec_commands,
    evaluation_commands,
    untrusted_commands,
)

ROOT = Path(__file__).resolve().parents[2]
pytestmark = pytest.mark.skipif(
    shutil.which("ssh") is None, reason="needs the OpenSSH client"
)




def _as_user_folder(path):
    """On Windows, give pytest's folder the ACL of a user's own folder.

    pytest creates it with an OWNER RIGHTS entry that the files inside
    inherit, and OpenSSH for Windows refuses such a file when it is
    included ("Bad permissions"); a user's own folders have no such entry.
    """
    if sys.platform == "win32":
        from sshtune.platform.windows.acl import drop_owner_rights

        drop_owner_rights(path)

def _ssh_g(args, host):
    out = subprocess.run(
        ["ssh", *args, "-G", host], capture_output=True, text=True, check=True,
        stdin=subprocess.DEVNULL,
    ).stdout
    return [
        [line.strip().split(" ", 1)[0].lower(), *line.strip().split(" ", 1)[1:]]
        for line in out.splitlines() if line.strip()
    ]


def _ssh_compression_yes() -> str:
    """What this ssh reports for ``Compression yes``: "yes", or "UNKNOWN"
    from an ssh built without zlib (macOS's, OpenSSH 9.9p2 / LibreSSL)."""
    import subprocess

    out = subprocess.run(["ssh", "-G", "-F", os.devnull, "-o", "Compression=yes", "x"],
                         capture_output=True, text=True).stdout
    return next((line.split(None, 1)[1] for line in out.splitlines()
                 if line.startswith("compression ")), "")


def _pairs(evaluation):
    return [[item.key, item.value] for item in evaluation.values]


def _request(text, host="web1", **kwargs):
    return EvaluateSshConfigDraftRequest(text=text, host=host, **kwargs)


# -- a root other than ~/.ssh/config is launched with -F --------------------------

def test_a_draft_of_another_root_matches_the_saved_launch(tmp_path):
    _as_user_folder(tmp_path)
    included = tmp_path / "extra.conf"
    included.write_text("Host web*\n    Port 2200\n    Compression yes\n")
    root = tmp_path / "isolated" / "config"
    root.parent.mkdir()
    root.write_text("Host web1\n    User old\n")
    draft = textwrap.dedent(f"""\
        ServerAliveInterval 30
        Include {included}

        Host web1 !bad
            User deploy
            Port 2222

        Match host web1 user deploy
            ForwardAgent yes

        Host *
            User fallback
            ChallengeResponseAuthentication no
        """)
    context = DraftContext(str(root))
    evaluation = evaluate_draft(_request(draft), context, execute=True)
    assert evaluation.evaluated, evaluation.errors
    assert evaluation.system_config == ""          # -F: no system-wide file

    root.write_text(draft)                         # save
    launched = _ssh_g(["-F", str(root)], "web1")
    assert _pairs(evaluation) == launched

    values = dict(_pairs(evaluation))
    assert values["port"] == "2200"                # the Include comes first
    assert values["user"] == "deploy"
    assert values["forwardagent"] == "yes"         # Match user sees the resolved user


# -- default mode: no -F, the system-wide file applies -------------------------

_SANDBOX_SCRIPT = r"""
import json, subprocess, sys
sys.path.insert(0, sys.argv[1])
from sshtune.models import EvaluateSshConfigDraftRequest
from sshtune.core.ssh_config_draft import DraftContext, evaluate_draft
from sshtune.platform.paths import openssh_user_dir

root = openssh_user_dir() / "config"
draft = open(sys.argv[2]).read()
host = sys.argv[3]
trusted = tuple(sys.argv[4:])
evaluation = evaluate_draft(
    EvaluateSshConfigDraftRequest(text=draft, host=host),
    DraftContext(str(root)),
    trusted, execute=True,
)
with open(root, "w") as handle:          # save the draft
    handle.write(draft)
launched = subprocess.run(                # a launch: no -F
    ["ssh", "-G", host], capture_output=True, text=True, check=True,
    stdin=subprocess.DEVNULL,
).stdout
print(json.dumps({
    "draft": [[v.key, v.value] for v in evaluation.values],
    # ssh -G prints one keyword in mixed case; keywords are compared lower-case.
    "launched": [
        [l.strip().split(" ", 1)[0].lower(), *l.strip().split(" ", 1)[1:]]
        for l in launched.splitlines() if l.strip()
    ],
    "system_config": evaluation.system_config,
    "errors": [e.diagnostic for e in evaluation.errors],
    "sources": [[s.key, s.file, s.line, s.block] for s in evaluation.sources],
    "matched": list(evaluation.matched_blocks),
    "pending": list(evaluation.pending_exec),
}))
"""


def _run_in_default_mode_sandbox(tmp_path, *, user_files, system_files, draft, host,
                                 trusted=()):
    from sshtune.platform.paths import openssh_user_dir

    bwrap = shutil.which("bwrap")
    user_dir = openssh_user_dir()
    if bwrap is None or not user_dir.is_dir() or not os.path.isdir("/etc/ssh"):
        pytest.skip("needs bwrap, ~/.ssh and /etc/ssh to stand in for a real launch")
    fake_user = tmp_path / "user_ssh"
    fake_system = tmp_path / "etc_ssh"
    for base, files in ((fake_user, user_files), (fake_system, system_files)):
        base.mkdir()
        for name, text in files.items():
            path = base / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(textwrap.dedent(text))
            path.chmod(0o600 if base is fake_user else 0o644)
        base.chmod(0o700 if base is fake_user else 0o755)
    draft_file = tmp_path / "draft"
    draft_file.write_text(textwrap.dedent(draft))
    scratch = tmp_path / "tmp"          # the sandbox's root is read-only
    scratch.mkdir()
    script = tmp_path / "in_sandbox.py"
    script.write_text(_SANDBOX_SCRIPT)
    command = [
        bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
        "--bind", str(fake_user), str(user_dir),
        "--ro-bind", str(fake_system), "/etc/ssh",
        "--bind", str(tmp_path), str(tmp_path),
        "--setenv", "TMPDIR", str(scratch),
        # OpenSSH finds ~/.ssh/config through the password database, but
        # expands a relative Include with glob(), which follows $HOME. The
        # test suite runs with a scratch $HOME; a real session does not.
        "--setenv", "HOME", str(user_dir.parent),
        sys.executable, str(script), str(ROOT / "src"), str(draft_file), host,
        *trusted,
    ]
    probe = subprocess.run(command[:command.index(sys.executable)] + ["true"],
                           capture_output=True, text=True)
    if probe.returncode != 0:
        pytest.skip(f"bwrap cannot build the sandbox here: {probe.stderr.strip()[:200]}")
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout.strip().splitlines()[-1])


SYSTEM_FILES = {
    # A system-wide default, and a relative Include: on its own OpenSSH
    # looks for it next to the file (/etc/ssh), not in ~/.ssh.
    "ssh_config": """\
        Include ssh_config.d/*.conf
        Host *
            ServerAliveInterval 41
            User system-user
            HashKnownHosts yes
        """,
    "ssh_config.d/10-site.conf": """\
        Host *
            Compression yes
        """,
}
USER_FILES = {
    "config": "Host web1\n    User old\n",
    # Read through a relative Include of the draft, which OpenSSH resolves
    # in ~/.ssh.
    "conf.d/work.conf": """\
        Host web*
            Port 2200
            ProxyJump bastion
        """,
    # Same name as the system's directory: must not be read for its Include.
    "ssh_config.d/10-site.conf": "Host *\n    Compression no\n    LogLevel DEBUG\n",
}
DRAFT = """\
    Include conf.d/*.conf

    Host web1
        Port 2222
        IdentityFile ~/.ssh/id_work

    Match host web1 exec "true"
        ForwardAgent yes

    Host *
        ServerAliveCountMax 5
    """


def test_default_mode_draft_matches_the_saved_launch(tmp_path):
    """The Include and the system-wide default reach the draft as they
    reach a launch (``ssh host`` with no ``-F``)."""
    user_files = dict(USER_FILES, config='Match host web1 exec "true"\n    User old\n')
    result = _run_in_default_mode_sandbox(
        tmp_path, user_files=user_files, system_files=SYSTEM_FILES,
        draft=DRAFT, host="web1", trusted=("true",),
    )
    assert result["errors"] == [] and result["pending"] == []
    assert result["draft"] == result["launched"]

    values = dict(result["launched"])
    assert values["port"] == "2200"                 # the draft's Include
    assert values["proxyjump"] == "bastion"
    assert values["serveraliveinterval"] == "41"    # the system-wide default
    assert values["user"] == "system-user"
    assert values["compression"] == "yes"           # /etc/ssh/ssh_config.d, not ~/.ssh
    assert values["loglevel"] != "debug"
    assert values["forwardagent"] == "yes"
    assert result["system_config"] == "/etc/ssh/ssh_config"
    sources = {key: (file, block) for key, file, _line, block in result["sources"]}
    assert sources["serveraliveinterval"] == ("/etc/ssh/ssh_config", "Host *")
    assert sources["port"][0].endswith("conf.d/work.conf")
    assert sources["serveralivecountmax"] == ("", "Host *")
    # The system file's relative Include reads /etc/ssh/ssh_config.d, not
    # the ~/.ssh folder of the same name (whose LogLevel ssh never reads).
    assert sources["compression"] == ("/etc/ssh/ssh_config.d/10-site.conf", "Host *")
    assert "loglevel" not in sources


def test_a_saved_command_waits_for_trust_in_the_real_launch_context(tmp_path):
    """The user's own ~/.ssh/config, opened unchanged: its command is
    asked about like a new one, and nothing runs until it is trusted."""
    saved = 'Match host web1 exec "true"\n    User old\n'
    user_files = dict(USER_FILES, config=saved)
    (tmp_path / "one").mkdir()
    (tmp_path / "two").mkdir()
    untrusted = _run_in_default_mode_sandbox(
        tmp_path / "one", user_files=user_files, system_files=SYSTEM_FILES,
        draft=saved, host="web1",
    )
    assert untrusted["pending"] == ["true"] and untrusted["draft"] == []
    trusted = _run_in_default_mode_sandbox(
        tmp_path / "two", user_files=user_files, system_files=SYSTEM_FILES,
        draft=saved, host="web1", trusted=("true",),
    )
    assert trusted["pending"] == [] and trusted["draft"] == trusted["launched"]


def test_a_system_wide_command_waits_for_trust(tmp_path):
    system_files = dict(SYSTEM_FILES)
    system_files["ssh_config.d/20-exec.conf"] = 'Match exec "true"\n    Compression no\n'
    result = _run_in_default_mode_sandbox(
        tmp_path, user_files=USER_FILES, system_files=system_files,
        draft="Host web1\n    Port 2222\n", host="web1",
    )
    assert result["pending"] == ["true"] and result["draft"] == []


def test_a_user_value_beats_the_system_default_in_the_draft_too(tmp_path):
    result = _run_in_default_mode_sandbox(
        tmp_path, user_files=USER_FILES, system_files=SYSTEM_FILES,
        draft="Host *\n    ServerAliveInterval 5\n", host="anything",
    )
    assert result["draft"] == result["launched"]
    assert dict(result["launched"])["serveraliveinterval"] == "5"


def test_a_root_that_includes_itself_reads_the_draft_there_too(tmp_path):
    """Saved, the draft is what its own ``Include`` reads: one that
    includes itself loops in OpenSSH, so the draft must not resolve,
    however the saved file reads."""
    _as_user_folder(tmp_path)
    root = tmp_path / "config"
    root.write_text("Host web1\n    User old\n")
    draft = f'Host web1\n    User me\nInclude "{root}"\n'
    evaluation = evaluate_draft(_request(draft), DraftContext(str(root)), execute=True)
    root.write_text(draft)                         # save
    launched = subprocess.run(["ssh", "-F", str(root), "-G", "web1"],
                              capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert launched.returncode != 0
    assert evaluation.errors and evaluation.values == ()


# -- what the evaluation reports ----------------------------------------------

def _isolated(tmp_path, draft, host="web1", saved="", trusted=(), **kwargs):
    """Evaluate *draft* as the draft of a root outside ~/.ssh (launched
    with -F), whose saved text is *saved*."""
    root = tmp_path / "config"
    root.write_text(saved)
    return evaluate_draft(
        _request(textwrap.dedent(draft), host, **kwargs),
        DraftContext(str(root)), trusted, execute=True,
    )


def test_blocks_that_apply_are_openssh_s_answer(tmp_path):
    evaluation = _isolated(tmp_path, """\
        Host web1 !web1
            User never
        Host web? !bad
            User pattern
        Match host *.example.com
            User domain
        Match all
            Port 2022
        """)
    assert evaluation.matched_blocks == (3, 7)
    states = {line.line: line.state for line in evaluation.lines}
    assert states[2] is SshConfigDraftLineState.INACTIVE
    assert states[4] is SshConfigDraftLineState.APPLIED
    assert states[6] is SshConfigDraftLineState.INACTIVE
    assert states[8] is SshConfigDraftLineState.APPLIED


def test_only_the_first_setenv_line_is_used(tmp_path):
    """SetEnv is not collected like SendEnv: OpenSSH uses its first line
    whole and ignores every later one, whatever variables it names."""
    evaluation = _isolated(tmp_path, """\
        Host web1
            SetEnv A=1
            SendEnv X
        Host *
            SetEnv B=2 A=3
            SendEnv Y
        """)
    lines = {line.line: line for line in evaluation.lines}
    assert dict(_pairs(evaluation))["setenv"] == "A=1"
    assert lines[2].state is SshConfigDraftLineState.APPLIED
    assert lines[5].state is SshConfigDraftLineState.SHADOWED
    assert lines[5].decided_line == 2
    assert lines[3].state is SshConfigDraftLineState.ACCUMULATED
    assert lines[6].state is SshConfigDraftLineState.ACCUMULATED
    assert [(s.key, s.line) for s in evaluation.sources if s.key == "setenv"] == [("setenv", 2)]


def _proxyjump_none_stops_proxycommand(tmp_path) -> bool:
    """What this ssh does: OpenSSH 9.6 and 10.2 use a ProxyCommand after
    ``ProxyJump none``; macOS's 9.9p2 does not."""
    config = tmp_path / "probe_config"
    config.write_text("ProxyJump none\nProxyCommand nc %h %p\n")
    out = subprocess.run(["ssh", "-F", str(config), "-G", "web1"], capture_output=True,
                         text=True, stdin=subprocess.DEVNULL).stdout
    return "proxycommand nc %h %p" not in out.lower()


def test_proxyjump_none_and_a_later_proxycommand(tmp_path):
    """ProxyJump and ProxyCommand share one place, first come first served.
    Whether ``ProxyJump none`` takes it differs between OpenSSH versions:
    the evaluation follows the installed ssh (its tags say which line it
    used)."""
    _as_user_folder(tmp_path)
    stops = _proxyjump_none_stops_proxycommand(tmp_path)
    evaluation = _isolated(tmp_path, """\
        Host web1
            ProxyJump none
        Host *
            ProxyJump jump
            ProxyCommand nc %h %p
        """)
    lines = {line.line: line for line in evaluation.lines}
    assert lines[2].state is SshConfigDraftLineState.APPLIED
    assert lines[4].state is SshConfigDraftLineState.SHADOWED
    assert lines[4].decided_line == 2
    if stops:
        assert "proxycommand" not in dict(_pairs(evaluation))
        assert lines[5].state is SshConfigDraftLineState.SHADOWED
    else:
        assert dict(_pairs(evaluation))["proxycommand"] == "nc %h %p"
        assert lines[5].state is SshConfigDraftLineState.APPLIED
        assert ("proxycommand", 5) in [(s.key, s.line) for s in evaluation.sources]

    evaluation = _isolated(tmp_path, """\
        Host web1
            ProxyCommand none
        Host *
            ProxyJump jump
            ProxyCommand nc %h %p
        """)
    lines = {line.line: line for line in evaluation.lines}
    assert lines[4].state is SshConfigDraftLineState.SHADOWED
    assert lines[5].state is SshConfigDraftLineState.SHADOWED


def test_whether_an_included_block_applies_is_openssh_s_answer(tmp_path):
    """A Match block of an included file that does not apply is no value's
    source, even when it sets the value OpenSSH ends up with anyway (its
    default); one that applies is."""
    _as_user_folder(tmp_path)
    included = tmp_path / "inc.conf"
    included.write_text(
        "Match host web*\n    KbdInteractiveAuthentication yes\n"
        "Match host db*\n    ServerAliveInterval 20\n"
    )
    draft = f"Include {included}\n"
    other = {s.key: s for s in _isolated(tmp_path, draft, host="db1").sources}
    assert "kbdinteractiveauthentication" not in other
    assert (other["serveraliveinterval"].file, other["serveraliveinterval"].line) == (
        str(included), 4)
    web = {s.key: s for s in _isolated(tmp_path, draft, host="web1").sources}
    assert web["kbdinteractiveauthentication"].line == 2
    assert "serveraliveinterval" not in web


def test_openssh_names_the_lines_not_the_rules(tmp_path, monkeypatch):
    """With rules of which line wins that are wrong on purpose (SetEnv
    collected, ProxyJump none taking ProxyCommand's place), the tagged
    answer still names the lines OpenSSH uses."""
    from sshtune.core import ssh_config_draft, ssh_config_effective

    wrong = ssh_config_effective.ACCUMULATING_DIRECTIVES | {"setenv"}
    monkeypatch.setattr(ssh_config_draft, "ACCUMULATING_DIRECTIVES", wrong)
    monkeypatch.setattr(ssh_config_effective, "ACCUMULATING_DIRECTIVES", wrong)
    monkeypatch.setattr(ssh_config_draft, "_slot",
                        lambda setting, value="": ssh_config_draft._SHARED_SLOTS.get(setting, setting))
    evaluation = _isolated(tmp_path, """\
        Host web1
            SetEnv A=1
            ProxyJump none
            Port 2201
        Host *
            SetEnv B=2
            ProxyCommand nc %h %p
            Port 2201
        """)
    lines = {line.line: line for line in evaluation.lines}
    sources = {s.key: (s.line, s.inferred) for s in evaluation.sources}
    assert lines[2].state is SshConfigDraftLineState.APPLIED
    assert lines[6].state is SshConfigDraftLineState.SHADOWED and lines[6].decided_line == 2
    assert sources["setenv"] == (2, False)
    if _proxyjump_none_stops_proxycommand(tmp_path):        # macOS's 9.9p2
        assert lines[7].state is SshConfigDraftLineState.SHADOWED
    else:
        assert lines[7].state is SshConfigDraftLineState.APPLIED
        assert sources["proxycommand"] == (7, False)
    # The same value on two lines: OpenSSH's tag says which one.
    assert sources["port"] == (4, False)
    assert lines[8].state is SshConfigDraftLineState.SHADOWED and lines[8].decided_line == 4


def test_a_repeated_identity_file_or_forward_is_used_once(tmp_path):
    """OpenSSH lists a path or forward named on two lines once: the second
    line is not used, though its tag differs from the first's."""
    evaluation = _isolated(tmp_path, """\
        Host *
            IdentityFile /abc
            IdentityFile "/abc"
            IdentityFile /def
            LocalForward 8080 h:22
            LocalForward 8080 h:22
        """)
    lines = {line.line: line for line in evaluation.lines}
    assert lines[2].state is SshConfigDraftLineState.ACCUMULATED
    assert lines[3].state is SshConfigDraftLineState.SHADOWED
    assert lines[4].state is SshConfigDraftLineState.ACCUMULATED
    assert lines[5].state is not SshConfigDraftLineState.SHADOWED
    assert lines[6].state is SshConfigDraftLineState.SHADOWED


def test_a_quoted_sendenv_removal_is_a_removal():
    """SendEnv "-LANG" removes LANG as SendEnv -LANG does, so SendEnv lines
    keep their own values: a tag would turn the removal into an addition."""
    from sshtune.core.ssh_config_tags import Tagger

    text = 'Host *\n    SendEnv LANG\n    SendEnv "-LANG"\n'
    tagger = Tagger.for_texts("ab", [text], ())
    assert tagger.sendenv_removal
    assert tagger.tag(text, "") == text and "sendenv" not in tagger.tagged_keys


def test_a_tag_openssh_refuses_falls_back_to_the_rules(tmp_path, monkeypatch):
    """Should an OpenSSH refuse a tag value, the answer still comes: the
    lines are named by the rules, as before tags."""
    from sshtune.core import ssh_config_tags

    real = ssh_config_tags.Tagger._tag

    def bad(self, key):
        made = real(self, key)
        return (made[0], "not-a-port") if key == "port" and made else made

    monkeypatch.setattr(ssh_config_tags.Tagger, "_tag", bad)
    evaluation = _isolated(tmp_path, "Host web1\n    Port 2201\nHost *\n    Port 2202\n")
    assert evaluation.evaluated, evaluation.errors
    assert dict(_pairs(evaluation))["port"] == "2201"
    assert {s.key: s.line for s in evaluation.sources}["port"] == 2


def test_an_option_openssh_ignores_is_shown_ignored(tmp_path):
    """OpenSSH says, with -v, which lines it ignores (a retired option): such
    a line is Ignored, not Applied, and supplies nothing."""
    evaluation = _isolated(tmp_path, """\
        Host web1
            UseRoaming no
            Port 2201
        """)
    assert evaluation.evaluated, evaluation.errors
    lines = {line.line: line.state for line in evaluation.lines}
    assert lines[2] is SshConfigDraftLineState.IGNORED
    assert lines[3] is SshConfigDraftLineState.APPLIED
    assert 2 not in [s.line for s in evaluation.sources if not s.file]


def test_a_failure_s_message_leaves_out_the_debug_lines(tmp_path):
    evaluation = _isolated(tmp_path, "Host web1\n    Port nope\n")
    assert [e.diagnostic for e in evaluation.errors] == ["Bad port 'nope'."]


def test_line_states_and_what_decided_a_shadowed_line(tmp_path):
    evaluation = _isolated(tmp_path, """\
        Compression yes
        Host web1
            User first
            IdentityFile ~/.ssh/a
        Host *
            User second
            Compression no
            IdentityFile ~/.ssh/b
        """)
    lines = {line.line: line for line in evaluation.lines}
    assert lines[1].state is SshConfigDraftLineState.APPLIED
    assert lines[3].state is SshConfigDraftLineState.APPLIED
    assert lines[4].state is SshConfigDraftLineState.ACCUMULATED
    assert lines[8].state is SshConfigDraftLineState.ACCUMULATED
    assert lines[6].state is SshConfigDraftLineState.SHADOWED
    assert (lines[6].decided_line, lines[6].decided_block) == (3, "Host web1")
    assert (lines[7].decided_line, lines[7].decided_block) == (1, "")
    values = dict(_pairs(evaluation))
    assert values["user"] == "first" and values["compression"] == _ssh_compression_yes()
    assert "user" not in evaluation.defaults and "addressfamily" in evaluation.defaults


def test_a_rejected_draft_reports_openssh_s_line(tmp_path):
    evaluation = _isolated(tmp_path, "Host a\n    Bogus yes\n", host="a")
    assert not evaluation.evaluated and evaluation.values == ()
    (error,) = evaluation.errors
    assert (error.file, error.line) == ("", 2)
    assert "bogus" in error.diagnostic.lower()


def test_command_line_user_and_port_are_honoured(tmp_path):
    evaluation = _isolated(
        tmp_path, "Match user alice\n    ForwardAgent yes\nHost *\n    Port 2222\n",
        user="alice", port=2200,
    )
    values = dict(_pairs(evaluation))
    assert values["user"] == "alice" and values["port"] == "2200"
    assert values["forwardagent"] == "yes"


# -- Match exec is not run because a key was pressed ---------------------------

def test_exec_commands_are_found_in_every_spelling():
    text = (
        'Match host a exec "test -f /x y"\n'
        "match !exec=/bin/false user b\n"
        "Host exec\n    User exec\n"
        '# Match exec "commented"\n'
    )
    assert exec_commands(text) == ("test -f /x y", "/bin/false")


def test_a_new_exec_command_waits_for_consent(tmp_path):
    marker = tmp_path / "ran"
    draft = f'Match exec "touch {marker}"\n    User x\n'
    pending = _isolated(tmp_path, draft)
    assert pending.pending_exec == (f"touch {marker}",)
    assert not pending.evaluated and not marker.exists()

    allowed = _isolated(tmp_path, draft, allowed_exec=(f"touch {marker}",))
    assert allowed.evaluated and marker.exists()
    assert dict(_pairs(allowed))["user"] == "x"


def test_agreeing_to_one_command_does_not_cover_another(tmp_path):
    """Review P1: consent is to a command, word for word. A command edited
    afterwards, or a second new one, keeps the draft pending."""
    first, second = tmp_path / "first", tmp_path / "second"
    agreed = (f"touch {first}",)
    edited = _isolated(
        tmp_path, f'Match exec "touch {second}"\n    User x\n', allowed_exec=agreed,
    )
    assert edited.pending_exec == (f"touch {second}",) and not second.exists()
    both = _isolated(
        tmp_path,
        f'Match exec "touch {first}"\n    User x\n'
        f'Match exec "touch {second}"\n    User y\n',
        allowed_exec=agreed,
    )
    assert both.pending_exec == (f"touch {second}",)
    assert not first.exists() and not second.exists()   # nothing ran at all


def test_a_superseded_evaluation_stops_and_leaves_nothing_running(tmp_path):
    """Review P1: an obsolete evaluation is abandoned, not waited for."""
    import threading
    import time

    from sshtune.core.ssh_config_draft import DraftEvaluationCancelled

    command = "sleep 47.3"
    flag = threading.Event()
    threading.Timer(0.3, flag.set).start()
    root = tmp_path / "config"
    root.write_text("")
    started = time.monotonic()
    with pytest.raises(DraftEvaluationCancelled):
        evaluate_draft(
            _request(f'Match exec "{command}"\n    User x\n', allowed_exec=(command,)),
            DraftContext(str(root)), (), flag.is_set, execute=True,
        )
    assert time.monotonic() - started < 5
    if os.name != "nt":  # no ps on Windows; there taskkill /T ends the tree
        time.sleep(0.3)
        running = subprocess.run(["ps", "-eo", "args"], capture_output=True, text=True).stdout
        assert command not in [line.strip() for line in running.splitlines()]


def test_one_evaluation_has_one_time_budget(tmp_path, monkeypatch):
    from sshtune.core import ssh_config_draft

    monkeypatch.setattr(ssh_config_draft, "_EVALUATION_BUDGET", 0.4)
    import time

    started = time.monotonic()
    evaluation = _isolated(
        tmp_path, 'Match exec "sleep 20"\n    User x\n', allowed_exec=("sleep 20",),
    )
    assert time.monotonic() - started < 5
    assert not evaluation.evaluated and "timed out" in evaluation.errors[0].diagnostic


@pytest.mark.parametrize("body, used, unused", [
    (("ProxyJump bastion", "ProxyCommand direct-proxy"), "proxyjump", 3),
    (("ProxyCommand direct-proxy", "ProxyJump bastion"), "proxycommand", 3),
])
def test_proxyjump_and_proxycommand_share_one_slot(tmp_path, body, used, unused):
    """Review P2: OpenSSH uses whichever comes first and ignores the other,
    so only one of the two lines is the source."""
    draft = "Host web1\n" + "".join(f"    {line}\n" for line in body)
    evaluation = _isolated(tmp_path, draft)
    values = dict(_pairs(evaluation))
    assert values[used] not in ("", "none")
    states = {line.line: line for line in evaluation.lines}
    assert states[2].state is SshConfigDraftLineState.APPLIED
    assert states[unused].state is SshConfigDraftLineState.SHADOWED
    assert states[unused].decided_line == 2
    assert [s.key for s in evaluation.sources if s.key.startswith("proxy")] == [used]


def test_a_saved_exec_command_waits_for_trust_like_a_new_one(tmp_path):
    """sshtune opens files from anywhere: being saved is no reason to run
    a command. Trust, word for word, is."""
    marker = tmp_path / "ran"
    draft = f'Match exec "touch {marker}"\n    User x\nHost *\n    Port 2222\n'
    pending = _isolated(tmp_path, draft, saved=draft)
    assert pending.pending_exec == (f"touch {marker}",) and not marker.exists()
    trusted = _isolated(tmp_path, draft, saved=draft, trusted=(f"touch {marker}",))
    assert trusted.evaluated and trusted.matched_blocks == (1, 3) and marker.exists()


# -- through the application service -------------------------------------------

@pytest.mark.parametrize("line, command", [
    ('"Match" exec "touch {m}"', "touch {m}"),            # a quoted keyword
    ('Match host exec exec "touch {m}"', "touch {m}"),    # an argument named exec
    ('Match originalhost=exec exec="touch {m}"', "touch {m}"),
])
def test_exec_is_found_however_the_line_is_written(tmp_path, line, command):
    marker = tmp_path / "ran"
    draft = line.format(m=marker) + "\n    User x\n"
    assert exec_commands(draft) == (command.format(m=marker),)
    pending = _isolated(tmp_path, draft, host="exec")
    assert pending.pending_exec == (command.format(m=marker),) and not marker.exists()


def test_a_criterion_argument_named_exec_is_not_a_command():
    assert exec_commands("Match host exec user exec\n") == ()
    assert exec_commands("Match all\nMatch canonical final host x\n") == ()


def test_a_new_include_brings_its_file_s_commands(tmp_path):
    marker = tmp_path / "ran"
    included = tmp_path / "extra.conf"
    included.write_text(f'Match exec "touch {marker}"\n    User z\n')
    draft = f"Include {included}\nHost *\n    Port 2222\n"
    pending = _isolated(tmp_path, draft)
    assert pending.pending_exec == (f"touch {marker}",) and not marker.exists()
    # Saved already: still asked about until trusted.
    root = tmp_path / "config"
    root.write_text(draft)
    assert untrusted_commands(draft, DraftContext(str(root))) == (f"touch {marker}",)
    assert untrusted_commands(
        draft, DraftContext(str(root)), (f"touch {marker}",)
    ) == ()


def test_no_answer_about_the_blocks_is_no_answer_at_all(tmp_path, monkeypatch):
    """Review: when the second question failed, the values came back with
    every block reported as skipped."""
    from sshtune.core import ssh_config_draft

    real = ssh_config_draft._query

    def query(config_file, host, run=None, **kwargs):
        if os.path.basename(os.path.dirname(config_file)) == "probed":
            return {}, [], "ssh -G timed out"
        return real(config_file, host, run, **kwargs)

    monkeypatch.setattr(ssh_config_draft, "_query", query)
    evaluation = _isolated(tmp_path, "Host web1\n    User x\n")
    assert not evaluation.evaluated and evaluation.values == ()
    assert "timed out" in evaluation.errors[0].diagnostic


# -- the draft of an included file ------------------------------------------------

def _included_tree(tmp_path):
    _as_user_folder(tmp_path)
    inc, deep, root = tmp_path / "inc.conf", tmp_path / "deep.conf", tmp_path / "config"
    inc_text = (
        f"Compression yes\nHost a.prod\n    User incuser\n    Port 2200\n"
        f"    Include {deep}\nHost b\n    User bob\n"
    )
    inc.write_text(inc_text)
    deep.write_text("ForwardAgent yes\nUser deepuser\n")
    root.write_text(
        f"Host *.prod\n    User rootuser\n    Include {inc}\n"
        "Host *\n    Port 99\n    ForwardAgent no\n"
    )
    return root, inc, inc_text, deep


def _included(root, target, text, host):
    return evaluate_draft(
        _request(text, host),
        DraftContext(str(root), target_path=str(target)), execute=True,
    )


def _states(evaluation):
    return {item.line: item.state for item in evaluation.lines}


def test_an_included_file_s_draft_is_read_where_the_root_reads_it(tmp_path):
    """Its lines win or lose against what OpenSSH read before reaching it,
    and the values are those of a launch after the draft is saved."""
    State = SshConfigDraftLineState
    root, inc, text, _deep = _included_tree(tmp_path)
    draft = text.replace("Port 2200", "Port 2201")
    evaluation = _included(root, inc, draft, "a.prod")
    assert evaluation.evaluated, evaluation.errors
    assert evaluation.matched_blocks == (2,)
    assert _states(evaluation) == {
        1: State.APPLIED, 3: State.SHADOWED, 4: State.APPLIED,
        5: State.INCLUDE, 7: State.INACTIVE,
    }
    shadowed = next(item for item in evaluation.lines if item.line == 3)
    assert (shadowed.decided_file, shadowed.decided_line) == (str(root), 2)

    inc.write_text(draft)                       # saved: a launch reads this
    assert _pairs(evaluation) == _ssh_g(["-F", str(root)], "a.prod")


def test_an_included_file_the_root_does_not_read_for_the_host_does_nothing(tmp_path):
    """The Include stands under ``Host *.prod``: for another host the file
    is not read, whatever its own Host lines say."""
    root, inc, text, _deep = _included_tree(tmp_path)
    evaluation = _included(root, inc, text, "b")
    assert evaluation.evaluated, evaluation.errors
    assert evaluation.matched_blocks == ()
    assert set(_states(evaluation).values()) == {SshConfigDraftLineState.INACTIVE}


def test_a_file_included_by_an_included_file(tmp_path):
    State = SshConfigDraftLineState
    root, _inc, _text, deep = _included_tree(tmp_path)
    evaluation = _included(root, deep, "ForwardAgent yes\nUser deepuser\n", "a.prod")
    assert evaluation.evaluated, evaluation.errors
    assert _states(evaluation) == {1: State.APPLIED, 2: State.SHADOWED}

    rejected = _included(root, deep, "ForwardAgent yes\nBogusOption 1\n", "a.prod")
    assert [(e.file, e.line) for e in rejected.errors] == [("", 2)]   # the draft's line


def test_a_file_the_configuration_does_not_read_is_not_evaluated(tmp_path):
    root, _inc, _text, _deep = _included_tree(tmp_path)
    evaluation = _included(root, tmp_path / "elsewhere.conf", "User x\n", "a.prod")
    assert not evaluation.evaluated and evaluation.errors


def test_the_root_s_commands_count_for_the_draft_of_an_included_file(tmp_path):
    """Editing an included file evaluates the whole configuration: the
    root's commands run too, so they wait for trust as well."""
    _as_user_folder(tmp_path)
    marker = tmp_path / "ran"
    inc, root = tmp_path / "inc.conf", tmp_path / "config"
    inc.write_text("Host a\n    User inc\n")
    root.write_text(f'Match exec "touch {marker}"\n    Port 2\nInclude {inc}\n')
    evaluation = _included(root, inc, "Host a\n    User changed\n", "a")
    assert evaluation.pending_exec == (f"touch {marker}",) and not marker.exists()


def test_the_system_file_s_commands_and_its_includes_are_listed(tmp_path, monkeypatch):
    from sshtune.core import ssh_config_draft

    etc = tmp_path / "etc"
    (etc / "conf.d").mkdir(parents=True)
    (etc / "ssh_config").write_text('Match exec "sys-one"\nInclude conf.d/*.conf\n')
    (etc / "conf.d" / "a.conf").write_text('Match exec "sys-two"\n')
    monkeypatch.setattr(ssh_config_draft, "launch_config_file", lambda root: None)
    monkeypatch.setattr(ssh_config_draft, "openssh_system_config", lambda: str(etc / "ssh_config"))
    root = tmp_path / "config"
    root.write_text("")
    context = DraftContext(str(root))
    assert evaluation_commands('Match exec "mine"\n', context) == ("mine", "sys-one", "sys-two")


@pytest.mark.skipif(os.name == "nt", reason="touch and POSIX quoting")
def test_every_command_openssh_runs_is_one_sshtune_asks_about(tmp_path):
    """Parity: run real ssh -G on many spellings of Match exec; whatever
    it ran must be among the commands sshtune would have asked about."""
    _as_user_folder(tmp_path)
    m = [tmp_path / f"m{index}" for index in range(8)]
    text = (
        f'Match exec "touch {m[0]}"\n    User a\n'
        f'match EXEC "touch {m[1]}"\n    User b\n'
        f'Match !exec "touch {m[2]}"\n    User c\n'
        f'Match host web1 exec "touch {m[3]}"\n    User d\n'
        f'Match exec="touch {m[4]}" host web1\n    User e\n'
        f'Match canonical exec "touch {m[5]}"\n    User f\n'
        f'Match final exec "touch {m[6]}"\n    User g\n'
        f'Match all\n    Port 2\nMatch user x exec "touch {m[7]}"\n    User h\n'
    )
    config = tmp_path / "config"
    config.write_text(text)
    subprocess.run(["ssh", "-G", "-F", str(config), "web1"], capture_output=True,
                   stdin=subprocess.DEVNULL, timeout=30)
    listed = set(exec_commands(text))
    ran = {f"touch {marker}" for marker in m if marker.exists()}
    assert ran, "ssh -G ran nothing: the test proves nothing"
    assert ran <= listed


def test_a_walk_that_fails_says_its_sources_are_incomplete(tmp_path, monkeypatch):
    """Review P1: a file the walk cannot read must not silently drop its
    sources; the answer says they are incomplete."""
    from sshtune.core import ssh_config_draft

    included = tmp_path / "extra.conf"
    included.write_text("Host web1\n    Port 2200\n")

    def broken(*_args, **_kwargs):
        raise RuntimeError("walk failed")

    monkeypatch.setattr(ssh_config_draft, "earlier_directives", broken)
    evaluation = _isolated(tmp_path, f"Include {included}\nHost web1\n    User x\n")
    assert evaluation.evaluated, evaluation.errors
    assert evaluation.sources_complete is False
    assert dict(_pairs(evaluation))["port"] == "2200"          # values still OpenSSH's

    monkeypatch.undo()
    whole = _isolated(tmp_path, f"Include {included}\nHost web1\n    User x\n")
    assert whole.sources_complete is True


def test_the_command_line_beats_the_configuration_s_lines(tmp_path):
    """ssh -l / -p win over every User / Port line: the value's source is
    the command line, and the line that would have set it has no effect."""
    State = SshConfigDraftLineState
    evaluation = _isolated(
        tmp_path, "Host web1\n    User deploy\n    Port 2222\n    Compression yes\n",
        user="alice", port=2200,
    )
    values = dict(_pairs(evaluation))
    assert values["user"] == "alice" and values["port"] == "2200"
    assert set(evaluation.command_line) == {"user", "port"}
    assert {s.key for s in evaluation.sources} == {"compression"}
    states = {item.line: item for item in evaluation.lines}
    assert states[2].state is State.SHADOWED and states[2].decided_line == 0
    assert states[3].state is State.SHADOWED
    assert states[4].state is State.APPLIED
    assert "user" not in evaluation.defaults and "port" not in evaluation.defaults


def test_sources_from_other_files_are_inferred_unless_tagged(tmp_path):
    """A line in an included file is sshtune's own reading, and marked so,
    unless OpenSSH named it through its tag (Port can carry one; a yes/no
    option cannot)."""
    _as_user_folder(tmp_path)
    included = tmp_path / "extra.conf"
    included.write_text("Host web1\n    Port 2200\n    Compression yes\n")
    evaluation = _isolated(tmp_path, f"Host web1\n    User x\nInclude {included}\n")
    sources = {s.key: s for s in evaluation.sources}
    assert sources["user"].inferred is False and sources["user"].file == ""
    assert sources["port"].inferred is False
    assert (sources["port"].file, sources["port"].line) == (str(included), 2)
    assert sources["compression"].inferred is True
    assert sources["compression"].file == str(included)


def test_openssh_s_second_pass_is_its_own_answer(tmp_path):
    """Match final (and canonical) make OpenSSH read the configuration
    twice; the evaluation is that answer, value for value."""
    _as_user_folder(tmp_path)
    draft = (
        "Host web\n    User first\n    HostName web.example.internal\n"
        "Match final host web.example.internal\n    Port 2299\n"
        "Match canonical\n    ServerAliveInterval 7\n"
        "Match final\n    User final\n"
    )
    evaluation = _isolated(tmp_path, draft, host="web")
    assert evaluation.evaluated, evaluation.errors
    config = tmp_path / "saved"
    config.write_text(draft)
    assert _pairs(evaluation) == _ssh_g(["-F", str(config)], "web")
    values = dict(_pairs(evaluation))
    assert (values["port"], values["user"], values["serveraliveinterval"]) == (
        "2299", "first", "7")
