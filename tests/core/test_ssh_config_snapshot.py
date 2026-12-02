"""One snapshot for the trust check, the evaluation and the launch (#12).

Each race is made deterministic: a file is changed at the moment OpenSSH
is about to read it, after the commands were checked. Whatever the change
would run must not run, and what OpenSSH reads must be what was checked.
Every command is a harmless ``touch`` of a marker file.
"""
from __future__ import annotations

import os
import subprocess

import pytest

from sshtune.backend import LocalBackend
from sshtune.core import connection_test as ct
from sshtune.core import ssh_config_draft
from sshtune.core.ssh_config_draft import DraftContext, evaluate_draft
from sshtune.core.ssh_config_snapshot import SnapshotError
from sshtune.core.target import parse_target
from sshtune.core.trust import TrustStore
from sshtune.models import EvaluateSshConfigDraftRequest

pytestmark = pytest.mark.skipif(os.name == "nt", reason="touch and POSIX modes")


def _values(evaluation):
    return {v.key: v.value for v in evaluation.values}


def _change_before_ssh_reads(monkeypatch, change):
    """Run *change* once, right before the first ``ssh -G`` of an
    evaluation: after the commands were checked."""
    real = ssh_config_draft._query
    done = []

    def query(config_file, host, run=None, **kwargs):
        if not done and config_file != os.devnull:
            done.append(True)
            change()
        return real(config_file, host, run, **kwargs)

    monkeypatch.setattr(ssh_config_draft, "_query", query)


def _system(monkeypatch, path):
    monkeypatch.setattr(ssh_config_draft, "launch_config_file", lambda root: None)
    monkeypatch.setattr(ssh_config_draft, "openssh_system_config", lambda: str(path))


@pytest.fixture
def tree(tmp_path):
    """root -> inc.conf -> deep.conf, and a system file with an include."""
    marker = tmp_path / "ran"
    deep = tmp_path / "deep.conf"
    deep.write_text("Host web\n    Port 2201\n")
    inc = tmp_path / "inc.conf"
    inc.write_text(f"Include {deep}\nHost web\n    User checked\n")
    etc = tmp_path / "etc"
    (etc / "conf.d").mkdir(parents=True)
    (etc / "conf.d" / "a.conf").write_text("Host web\n    Compression no\n")
    (etc / "ssh_config").write_text("Include conf.d/*.conf\n")
    root = tmp_path / "config"
    root.write_text(f"Include {inc}\n")
    for path in (deep, inc, root, etc / "ssh_config", etc / "conf.d" / "a.conf"):
        path.chmod(0o644)
    return dict(root=root, inc=inc, deep=deep, etc=etc, marker=marker,
                sys_inc=etc / "conf.d" / "a.conf")


@pytest.mark.parametrize("which", ["inc", "deep", "system", "sys_inc"])
def test_a_file_changed_after_the_check_is_not_what_ssh_reads(tree, monkeypatch, which):
    _system(monkeypatch, tree["etc"] / "ssh_config")
    path = tree["etc"] / "ssh_config" if which == "system" else tree[which]
    _change_before_ssh_reads(monkeypatch, lambda: path.write_text(
        f'Match exec "touch {tree["marker"]}"\n    User changed\n' + path.read_text()
    ))
    evaluation = evaluate_draft(
        EvaluateSshConfigDraftRequest(text=tree["root"].read_text(), host="web"),
        DraftContext(str(tree["root"])),
    )
    assert evaluation.evaluated, evaluation.errors
    assert not tree["marker"].exists()
    assert _values(evaluation)["user"] == "checked"
    assert (_values(evaluation)["port"], _values(evaluation)["compression"]) == ("2201", "no")


def test_the_root_changed_after_the_check_of_an_included_file_s_draft(tree, monkeypatch):
    root = tree["root"]
    _change_before_ssh_reads(monkeypatch, lambda: root.write_text(
        f'Match exec "touch {tree["marker"]}"\n    User changed\n' + root.read_text()
    ))
    evaluation = evaluate_draft(
        EvaluateSshConfigDraftRequest(text=tree["inc"].read_text(), host="web",
                                      file=str(tree["inc"])),
        DraftContext(str(root), target_path=str(tree["inc"])),
    )
    assert evaluation.evaluated, evaluation.errors
    assert not tree["marker"].exists() and _values(evaluation)["user"] == "checked"


def test_a_file_created_after_the_check_is_not_read(tmp_path, monkeypatch):
    marker = tmp_path / "ran"
    folder = tmp_path / "conf.d"
    folder.mkdir()
    root = tmp_path / "config"
    text = f"Include {folder}/*.conf\nHost web\n    User checked\n"
    late = folder / "late.conf"
    _change_before_ssh_reads(monkeypatch, lambda: late.write_text(
        f'Match exec "touch {marker}"\n    User late\n'
    ))
    evaluation = evaluate_draft(
        EvaluateSshConfigDraftRequest(text=text, host="web"), DraftContext(str(root))
    )
    assert evaluation.evaluated, evaluation.errors
    assert not marker.exists() and _values(evaluation)["user"] == "checked"


# -- the connection test: checked and launched from one snapshot --------------------

def _backend(tmp_path, root):
    return LocalBackend(root, TrustStore(tmp_path / "trust.json"))


def _ssh_g(config, host="web"):
    out = subprocess.run(["ssh", "-F", config, "-G", host], capture_output=True,
                         text=True, stdin=subprocess.DEVNULL, timeout=30)
    assert out.returncode == 0, out.stderr
    return dict(line.split(" ", 1) for line in out.stdout.splitlines() if " " in line)


def _includes_stay_inside(launch):
    for folder, _dirs, files in os.walk(launch.directory):
        for name in files:
            for line in open(os.path.join(folder, name), encoding="utf-8"):
                if line.strip().lower().startswith("include "):
                    for path in line.split()[1:]:
                        assert path.strip('"').startswith(launch.directory), line


@pytest.mark.parametrize("which", ["root", "inc", "deep", "sys_inc"])
def test_what_is_launched_is_what_was_checked(tree, tmp_path, monkeypatch, which):
    """A file changed between the check and the launch, or after it, adds
    nothing to what the launch runs: the launch reads its own copy."""
    _system(monkeypatch, tree["etc"] / "ssh_config")
    backend = _backend(tmp_path, tree["root"])
    path = tree[which]
    real = backend.evaluate_ssh_config_draft

    def evaluate_then_change(request, channel="editor", snapshot=None, **kwargs):
        answer = real(request, channel, snapshot, **kwargs)
        path.write_text(f"Host web\n    ProxyCommand touch {tree['marker']}\n"
                        f"    User changed\n" + path.read_text())
        return answer

    monkeypatch.setattr(backend, "evaluate_ssh_config_draft", evaluate_then_change)
    ready, launch = ct.check_and_prepare(
        backend, tree["root"].read_text(), "", parse_target("web"), local=False
    )
    try:
        assert ready.ready and launch is not None
        values = _ssh_g(launch.config)
        assert values["user"] == "checked" and values.get("proxycommand") in (None, "none")
        assert (values["port"], values["compression"]) == ("2201", "no")
        _includes_stay_inside(launch)
        assert launch.real_path(launch.config) == str(tree["root"])
    finally:
        if launch is not None:
            launch.cleanup()
    assert not tree["marker"].exists()


def test_a_command_in_an_include_still_waits_for_trust(tree, tmp_path, monkeypatch):
    tree["deep"].write_text(f"Host web\n    ProxyCommand touch {tree['marker']}\n")
    backend = _backend(tmp_path, tree["root"])
    ready, launch = ct.check_and_prepare(
        backend, tree["root"].read_text(), "", parse_target("web"), local=False
    )
    assert ready.pending == (f"touch {tree['marker']}",) and launch is None


# -- what cannot be copied faithfully is not read at all ----------------------------

def _broken(case, path):
    if case == "unreadable":
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            pytest.skip("root reads every file")
        path.chmod(0)
    elif case == "not_text":
        path.write_bytes(b"Host web\n    User \xff\xfe\n")
    elif case == "world_writable":
        path.chmod(0o666)


@pytest.mark.parametrize("case", ["unreadable", "not_text", "world_writable"])
def test_an_include_that_cannot_be_copied_fails_closed(tree, tmp_path, case):
    _broken(case, tree["deep"])
    text = tree["root"].read_text()
    context = DraftContext(str(tree["root"]))
    with pytest.raises(SnapshotError):
        context.snapshot(text)
    evaluation = evaluate_draft(EvaluateSshConfigDraftRequest(text=text, host="web"), context)
    assert not evaluation.evaluated and str(tree["deep"]) in evaluation.errors[0].diagnostic
    ready, launch = ct.check_and_prepare(
        _backend(tmp_path, tree["root"]), text, "", parse_target("web"), local=False
    )
    assert not ready.ready and ready.errors and launch is None


def test_openssh_refuses_a_world_writable_include_too(tree):
    """The rule copied is OpenSSH's own."""
    tree["deep"].chmod(0o666)
    out = subprocess.run(["ssh", "-F", str(tree["root"]), "-G", "web"],
                         capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=30)
    assert out.returncode != 0 and "Bad owner or permissions" in out.stderr


def test_a_snapshot_of_another_draft_is_refused(tree):
    context = DraftContext(str(tree["root"]))
    snapshot = context.snapshot("Host web\n    User one\n")
    evaluation = evaluate_draft(
        EvaluateSshConfigDraftRequest(text="Host web\n    User two\n", host="web"),
        context, snapshot=snapshot,
    )
    assert not evaluation.evaluated


def test_the_copy_matches_openssh_on_the_real_files(tree, tmp_path):
    """Parity: ssh -G on the snapshot is ssh -G on the files."""
    backend = _backend(tmp_path, tree["root"])
    launch = ct.prepare(backend, tree["root"].read_text(), "")
    try:
        assert _ssh_g(launch.config) == _ssh_g(str(tree["root"]))
    finally:
        launch.cleanup()


