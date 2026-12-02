"""Errors the backend reports to the editor: a stable code and a short
English message for logs. Wording shown to people lives in gtk/."""
from __future__ import annotations

from enum import Enum
from typing import Any, Mapping, Optional


class ErrorCode(str, Enum):
    INVALID_REQUEST = "invalid_request"
    VALIDATION_FAILED = "validation_failed"
    CONFIG_READ_FAILED = "config_read_failed"
    SSH_CONFIG_READ_ONLY = "ssh_config_read_only"
    STALE_EDITOR = "stale_editor"
    PERSISTENCE_FAILED = "persistence_failed"
    BACKUP_FAILED = "backup_failed"
    OPERATION_CANCELLED = "operation_cancelled"


class SshtuneError(Exception):
    def __init__(
        self, code: ErrorCode, message: str, *, details: Optional[Mapping[str, Any]] = None
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.details = dict(details or {})
