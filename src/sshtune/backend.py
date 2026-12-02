"""The editor's backend, in-process: read a file, save a file, evaluate a
draft, and the trust given to the configuration's commands, for one root.

The window calls these from worker threads. A newer
evaluation supersedes an older one still running: the older one's
``ssh`` is stopped and it raises ``OPERATION_CANCELLED``.
"""
from __future__ import annotations

import threading
from typing import Optional, Sequence, Tuple

from .core.ssh_config_draft import DraftContext, DraftEvaluationCancelled, evaluate_draft
from .core.ssh_config_snapshot import ConfigSnapshot
from .core.store import ConfigStore
from .core.trust import TrustStore
from .errors import ErrorCode, SshtuneError
from .models import (
    EvaluateSshConfigDraftRequest,
    SaveSshConfigTextRequest,
    SshConfigDraftEvaluation,
    SshConfigText,
)


class LocalBackend:
    def __init__(self, root_path, trust: Optional[TrustStore] = None) -> None:
        self.store = ConfigStore(root_path)
        self.trust = trust if trust is not None else TrustStore()
        self._lock = threading.Lock()
        #: The newest evaluation per caller ("channel"): a newer one cancels
        #: an older one of the same caller only. Shared, the editor's next
        #: keystroke cancelled a connection test's own check of the draft.
        self._generations = {}

    def get_ssh_config_text(self, file: str = "") -> SshConfigText:
        return self.store.get_text(file)

    def save_ssh_config_text(self, request: SaveSshConfigTextRequest) -> SshConfigText:
        if type(request) is not SaveSshConfigTextRequest:
            raise SshtuneError(ErrorCode.INVALID_REQUEST, "A save request is required")
        return self.store.replace_text(request.text, request.expected_revision, request.file)

    def evaluate_ssh_config_draft(
        self, request: EvaluateSshConfigDraftRequest, channel: str = "editor",
        snapshot: Optional[ConfigSnapshot] = None, execute: bool = False,
    ) -> SshConfigDraftEvaluation:
        """What OpenSSH would use. *snapshot*: the files as a connection
        test read them for its launch (default: read afresh). *execute*:
        whether trusted ``Match exec`` commands may run for this answer
        (see :func:`evaluate_draft`); by default nothing runs."""
        if type(request) is not EvaluateSshConfigDraftRequest:
            raise SshtuneError(ErrorCode.INVALID_REQUEST, "A draft request is required")
        with self._lock:
            mine = self._generations.get(channel, 0) + 1
            self._generations[channel] = mine
        try:
            return evaluate_draft(
                request, self.context(request.file), self.trusted_commands(),
                lambda: self._generations[channel] != mine,
                snapshot=snapshot, execute=execute,
            )
        except DraftEvaluationCancelled:
            raise SshtuneError(
                ErrorCode.OPERATION_CANCELLED, "The draft evaluation was superseded"
            ) from None

    def context(self, file: str = "") -> DraftContext:
        """How OpenSSH reads the configuration when *file* (empty: the
        root) is the one being edited."""
        target = str(self.store.config_file(file)) if file else None
        return DraftContext(root_path=str(self.store.root_path), target_path=target)

    def problems(self, texts=None):
        """What ssh would complain about in this configuration's files
        (:mod:`sshtune.core.diagnostics`); *texts* maps a path to unsaved
        text."""
        from .core.diagnostics import find_problems
        from .core.ssh_config_effective import launch_config_file

        root = self.store.root_path
        return find_problems(
            self.store.config_files(),
            root_checked=launch_config_file(str(root)) is None, texts=texts,
        )

    def trusted_commands(self) -> Tuple[str, ...]:
        return self.trust.trusted(self.store.root_path)

    def trust_commands(self, commands: Sequence[str]) -> None:
        """Allow *commands*, word for word, for this configuration."""
        self.trust.trust(self.store.root_path, commands)

    def forget_trust(self) -> None:
        self.trust.forget(self.store.root_path)
