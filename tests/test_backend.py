"""The in-process backend: trust gates evaluation; newer supersedes older."""
from __future__ import annotations

import threading
import time

import pytest

from sshtune.backend import LocalBackend
from sshtune.core.trust import TrustStore
from sshtune.errors import ErrorCode, SshtuneError
from sshtune.models import EvaluateSshConfigDraftRequest


def _backend(tmp_path, text):
    root = tmp_path / "config"
    root.write_text(text)
    return LocalBackend(root, TrustStore(tmp_path / "trust.json"))


def test_a_saved_command_runs_only_once_trusted(tmp_path):
    marker = tmp_path / "ran"
    text = f'Match exec "touch {marker}"\n    User x\n'
    backend = _backend(tmp_path, text)
    request = EvaluateSshConfigDraftRequest(text=text, host="web")
    pending = backend.evaluate_ssh_config_draft(request)
    assert pending.pending_exec == (f"touch {marker}",) and not marker.exists()

    backend.trust_commands(pending.pending_exec)
    # Trusted, but not asked to run it (the editor's background checks):
    # nothing runs, and the answer says why there is none (#16).
    blocked = backend.evaluate_ssh_config_draft(request)
    assert blocked.blocked_exec == (f"touch {marker}",) and not blocked.evaluated
    assert not marker.exists()
    evaluated = backend.evaluate_ssh_config_draft(request, execute=True)
    assert evaluated.evaluated and marker.exists()
    # Kept: a backend opened later on the same root trusts it too.
    again = LocalBackend(tmp_path / "config", TrustStore(tmp_path / "trust.json"))
    assert again.trusted_commands() == (f"touch {marker}",)


def test_a_newer_evaluation_supersedes_an_older_one(tmp_path):
    text = 'Match exec "sleep 30"\n    User x\n'
    backend = _backend(tmp_path, text)
    backend.trust_commands(["sleep 30"])
    failures = []

    def older():
        try:
            backend.evaluate_ssh_config_draft(
                EvaluateSshConfigDraftRequest(text=text, host="web"), execute=True,
            )
        except SshtuneError as error:
            failures.append(error.code)

    thread = threading.Thread(target=older)
    thread.start()
    time.sleep(0.5)
    started = time.monotonic()
    backend.evaluate_ssh_config_draft(
        EvaluateSshConfigDraftRequest(text="Host web\n    User y\n", host="web")
    )
    thread.join(timeout=10)
    assert failures == [ErrorCode.OPERATION_CANCELLED]
    assert time.monotonic() - started < 10


def test_a_connection_test_is_not_superseded_by_the_editor(tmp_path):
    """Seen on the macOS runner: Quick Check failed to start because the
    editor's next evaluation cancelled the test's own one."""
    text = 'Match exec "sleep 2"\n    User x\n'
    backend = _backend(tmp_path, text)
    backend.trust_commands(["sleep 2"])
    results = []

    def test_check():
        try:
            results.append(backend.evaluate_ssh_config_draft(
                EvaluateSshConfigDraftRequest(text=text, host="web"), channel="connection-test",
                execute=True,
            ).evaluated)
        except SshtuneError as error:
            results.append(error.code)

    thread = threading.Thread(target=test_check)
    thread.start()
    time.sleep(0.5)
    backend.evaluate_ssh_config_draft(
        EvaluateSshConfigDraftRequest(text="Host web\n    User y\n", host="web")
    )
    thread.join(timeout=20)
    assert results == [True]


def test_a_file_the_configuration_does_not_read_is_refused(tmp_path):
    backend = _backend(tmp_path, "Host a\n")
    with pytest.raises(SshtuneError):
        backend.evaluate_ssh_config_draft(EvaluateSshConfigDraftRequest(
            text="Host a\n", host="a", file=str(tmp_path / "other"),
        ))
