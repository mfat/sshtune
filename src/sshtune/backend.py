"""The editor's backend, in-process: the three calls SSH Pilot's daemon
answered (read a file, save a file, evaluate a draft), on one root.

The window calls these from worker threads. As the daemon did, a newer
evaluation supersedes an older one still running: the older one's
``ssh`` is stopped and it raises ``OPERATION_CANCELLED``.
"""
from __future__ import annotations

import threading
from typing import Optional

from .core.ssh_config_draft import DraftContext, DraftEvaluationCancelled, evaluate_draft
from .core.store import ConfigStore
from .errors import ErrorCode, SshtuneError
from .models import (
    EvaluateSshConfigDraftRequest,
    SaveSshConfigTextRequest,
    SshConfigDraftEvaluation,
    SshConfigText,
)


class LocalBackend:
    def __init__(self, root_path) -> None:
        self.store = ConfigStore(root_path)
        self._lock = threading.Lock()
        self._generation = 0

    def get_ssh_config_text(self, file: str = "") -> SshConfigText:
        return self.store.get_text(file)

    def save_ssh_config_text(self, request: SaveSshConfigTextRequest) -> SshConfigText:
        if type(request) is not SaveSshConfigTextRequest:
            raise SshtuneError(ErrorCode.INVALID_REQUEST, "A save request is required")
        return self.store.replace_text(request.text, request.expected_revision, request.file)

    def evaluate_ssh_config_draft(
        self, request: EvaluateSshConfigDraftRequest
    ) -> SshConfigDraftEvaluation:
        if type(request) is not EvaluateSshConfigDraftRequest:
            raise SshtuneError(ErrorCode.INVALID_REQUEST, "A draft request is required")
        with self._lock:
            self._generation += 1
            mine = self._generation
        target_path: Optional[str] = None
        if request.file:
            target_path = str(self.store.config_file(request.file))
        try:
            saved_text = self.store.get_text(request.file).text
        except SshtuneError:
            saved_text = ""
        # M1: a saved file is not yet trusted (docs/architecture.md, P0);
        # until per-root trust exists, saved Match exec commands are treated
        # as SSH Pilot treats them.
        context = DraftContext(
            root_path=str(self.store.root_path), isolated=False, target_path=target_path
        )
        try:
            return evaluate_draft(
                request, context, saved_text, lambda: self._generation != mine
            )
        except DraftEvaluationCancelled:
            raise SshtuneError(
                ErrorCode.OPERATION_CANCELLED, "The draft evaluation was superseded"
            ) from None
