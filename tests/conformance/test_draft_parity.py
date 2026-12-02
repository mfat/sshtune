"""Draft parity: what sshtune says an unsaved edit does is what OpenSSH does
once it is saved, and the lines it names behind each value are those
OpenSSH takes it from.

sshtune cannot hand OpenSSH an unsaved draft as the real file: it copies
the draft and the files it reads into a private snapshot, points each
``Include`` at the copies and adds the system-wide file by hand. Any slip
there gives an answer that still comes from ``ssh -G``, only about a
different configuration. This suite checks that rewriting against an
oracle that uses none of it: in a bwrap sandbox whose ``~/.ssh`` and
``/etc/ssh`` are the corpus case's own folders, the draft is saved for real
and plain ``ssh -G`` is asked, as a launch would ask it.

Every case under ``corpus/`` is run for each launch it lists: ``default``
(the root is ``~/.ssh/config``; no ``-F``, the system-wide file applies) and
``other`` (a root elsewhere, launched with ``-F``). A case is a folder:

* ``case.toml``: ``description``; ``hosts``, each asked as ``ssh -G host``;
  optionally ``queries`` (``{host, user, port}``: ``-l``/``-p`` on the
  command line), ``launches`` (default both), ``draft_of`` (the draft
  stands for this file under ``user/``, read through ``Include``, instead
  of the root), ``trusted`` (``Match exec`` commands allowed to run),
  ``links`` (``{"path under user/" = "target"}``: symlinks made in the
  sandbox), and ``expect``: ``values`` (default: every query must resolve,
  so a case cannot pass by both sides failing), ``error`` (every query must
  fail on both sides) or ``any`` (whatever this OpenSSH makes of it, as
  long as both sides agree; for keywords newer than some supported
  versions).
* ``draft``: the edited text, as bytes (CRLF, a BOM: kept as they are).
* ``user/``: ``~/.ssh`` as saved; ``user/config`` is the saved root.
* ``system/``: ``/etc/ssh``; empty when absent. With ``system = "host"``
  in ``case.toml``, a copy of this machine's own client configuration
  (``/etc/ssh/ssh_config`` and ``ssh_config.d/``) instead: a distribution's
  defaults (Fedora's crypto-policies Include, Debian's SendEnv), read as
  they ship. The copy, never the real file, is what the checks alter.

The second test checks the lines sshtune names, against the same saved
files: each line named as a value's source, or as collected with others,
is altered (a marker value where one is known, else blanked) and must move
that value in ``ssh -G``; each line named as shadowed, or as in a block
that does not apply, must not. See ``_openssh_oracle.py``.

Linux only (bwrap). Set ``SSHTUNE_REQUIRE_SANDBOX=1`` to fail instead of
skip when the sandbox cannot be built, as CI does.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

from _openssh_oracle import describe, wrong_claims

ROOT = Path(__file__).resolve().parents[2]
CORPUS = Path(__file__).resolve().parent / "corpus"
SANDBOX_SCRIPT = Path(__file__).resolve().parent / "_in_sandbox.py"
LAUNCHES = ("default", "other")


def _cases():
    params = []
    for folder in sorted(p for p in CORPUS.iterdir() if p.is_dir()):
        spec = tomllib.loads((folder / "case.toml").read_text())
        for launch in spec.get("launches", LAUNCHES):
            assert launch in LAUNCHES, f"{folder.name}: unknown launch {launch!r}"
            params.append(pytest.param(folder, spec, launch, id=f"{folder.name}-{launch}"))
    return params


def _unavailable(reason):
    if os.environ.get("SSHTUNE_REQUIRE_SANDBOX") == "1":
        pytest.fail(f"SSHTUNE_REQUIRE_SANDBOX=1, but {reason}")
    pytest.skip(reason)


def _copy_tree(source: Path, dest: Path, file_mode: int, dir_mode: int) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    if source.is_dir():
        for path in sorted(source.rglob("*")):
            out = dest / path.relative_to(source)
            if path.is_dir():
                out.mkdir(parents=True, exist_ok=True)
            else:
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(path.read_bytes())
                out.chmod(file_mode)
    for directory in [dest, *(p for p in dest.rglob("*") if p.is_dir())]:
        directory.chmod(dir_mode)


_RESULTS: dict = {}


def _run(tmp_path_factory, folder, spec, launch):
    """The sandbox's answers for one case and launch, run once for both tests."""
    key = (folder.name, launch)
    if key not in _RESULTS:
        try:
            _RESULTS[key] = ("ok", _run_case(
                tmp_path_factory.mktemp(f"{folder.name}-{launch}"), folder, spec, launch,
            ))
        except pytest.skip.Exception as skipped:
            _RESULTS[key] = ("skip", str(skipped))
    status, result = _RESULTS[key]
    if status == "skip":
        pytest.skip(result)
    return result


def _run_case(tmp_path, folder, spec, launch):
    if sys.platform != "linux":
        pytest.skip("the sandbox is bwrap: Linux only")
    if shutil.which("ssh") is None:
        _unavailable("there is no OpenSSH client")
    from sshtune.platform.paths import openssh_user_dir

    bwrap = shutil.which("bwrap")
    user_dir = openssh_user_dir()
    if bwrap is None:
        _unavailable("bwrap is not installed")
    if not user_dir.is_dir() or not os.path.isdir("/etc/ssh"):
        _unavailable("~/.ssh and /etc/ssh must exist to be stood in for")

    fake_user = tmp_path / "user_ssh"
    fake_system = tmp_path / "etc_ssh"
    _copy_tree(folder / "user", fake_user, 0o600, 0o700)
    if spec.get("system") == "host":
        _copy_host_client_config(fake_system)
    else:
        _copy_tree(folder / "system", fake_system, 0o644, 0o755)
    # Symlinks are made where the sandbox sees them: a target under ~/.ssh
    # is named as the sandbox names it.
    for link, target in spec.get("links", {}).items():
        path = fake_user / link
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() or path.is_symlink():
            path.unlink()
        path.symlink_to(target.replace("~/.ssh", str(user_dir)))

    if launch == "default":
        root = user_dir / "config"
        launch_f = False
    else:
        other = tmp_path / "other"
        other.mkdir(mode=0o700)
        root = other / "config"
        saved_root = fake_user / "config"
        root.write_bytes(saved_root.read_bytes() if saved_root.is_file() else b"")
        root.chmod(0o600)
        launch_f = True
    target = user_dir / spec["draft_of"] if "draft_of" in spec else root

    queries = [{"host": host} for host in spec.get("hosts", [])]
    queries += spec.get("queries", [])
    assert queries, f"{folder.name}: no hosts to ask about"
    case_file = tmp_path / "case.json"
    case_file.write_text(json.dumps({
        "root": str(root), "launch_f": launch_f, "target": str(target),
        "draft": str(folder / "draft"), "queries": queries,
        "trusted": spec.get("trusted", []),
    }))
    scratch = tmp_path / "tmp"          # the sandbox's root is read-only
    scratch.mkdir()
    command = [
        bwrap, "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
        "--bind", str(fake_user), str(user_dir),
        "--bind", str(fake_system), "/etc/ssh",     # its lines are altered too
        "--bind", str(tmp_path), str(tmp_path),
        "--setenv", "TMPDIR", str(scratch),
        # OpenSSH finds ~/.ssh/config through the password database but
        # expands a relative Include with glob(), which follows $HOME.
        "--setenv", "HOME", str(user_dir.parent),
        # sshtune's own data (backups) never goes to the real folder.
        "--setenv", "XDG_DATA_HOME", str(tmp_path / "xdg-data"),
    ]
    probe = subprocess.run([*command, "true"], capture_output=True, text=True)
    if probe.returncode != 0:
        _unavailable(f"bwrap cannot build the sandbox: {probe.stderr.strip()[:200]}")
    result = subprocess.run(
        [*command, sys.executable, str(SANDBOX_SCRIPT), str(ROOT / "src"), str(case_file)],
        capture_output=True, text=True, timeout=300,
    )
    assert result.returncode == 0, result.stderr
    return queries, json.loads(result.stdout.strip().splitlines()[-1])


def _copy_host_client_config(dest: Path) -> None:
    """This machine's ssh client configuration, as far as it can be read
    (the server's files and host keys are not the client's)."""
    dest.mkdir(parents=True, exist_ok=True)
    source = Path("/etc/ssh")
    wanted = [source / "ssh_config"]
    if (source / "ssh_config.d").is_dir():
        wanted += sorted((source / "ssh_config.d").rglob("*"))
    for path in wanted:
        out = dest / path.relative_to(source)
        if path.is_dir():
            out.mkdir(parents=True, exist_ok=True)
            continue
        try:
            data = path.read_bytes()
        except OSError:
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(data)
        out.chmod(0o644)
    for directory in [dest, *(p for p in dest.rglob("*") if p.is_dir())]:
        directory.chmod(0o755)


@pytest.mark.parametrize("folder, spec, launch", _cases())
def test_draft_matches_the_saved_launch(tmp_path_factory, folder, spec, launch):
    queries, answers = _run(tmp_path_factory, folder, spec, launch)
    expect = spec.get("expect", "values")
    for query, answer in zip(queries, answers):
        where = f"{folder.name} ({launch}), ssh -G for {query}"
        assert answer["pending"] == [] and answer["blocked"] == [], (
            f"{where}: commands not run: {answer['pending'] or answer['blocked']}"
        )
        if answer["launch_status"] == 0:
            assert answer["errors"] == [], (
                f"{where}: OpenSSH accepts the saved file, sshtune reported {answer['errors']}"
            )
            assert answer["values"] == answer["launched"], where
        else:
            assert answer["errors"] and answer["values"] == [], (
                f"{where}: OpenSSH refuses the saved file ({answer['launch_stderr']}), "
                f"sshtune gave values"
            )
        if expect == "values":
            assert answer["launch_status"] == 0, f"{where}: {answer['launch_stderr']}"
        elif expect == "error":
            assert answer["launch_status"] != 0, f"{where}: expected OpenSSH to refuse it"


@pytest.mark.parametrize("folder, spec, launch", _cases())
def test_named_lines_are_the_ones_openssh_uses(tmp_path_factory, folder, spec, launch):
    queries, answers = _run(tmp_path_factory, folder, spec, launch)
    wrong = [
        f"{folder.name} ({launch}), ssh -G for {query}: {describe(check)}"
        for query, answer in zip(queries, answers)
        for check in wrong_claims(answer.get("checks", ()))
    ]
    assert not wrong, "\n".join(wrong)
