"""Shared test setup."""
from __future__ import annotations

import sys

import pytest


@pytest.fixture(autouse=True)
def _tmp_path_without_owner_rights(request):
    """Windows, Python 3.13+: pytest's tmp_path carries an OWNER RIGHTS
    entry, and OpenSSH for Windows refuses every configuration file there
    ("Bad permissions"). sshtune drops it from its own folders; a user's
    files do not have it. Seen on the windows-2025 runner."""
    if sys.platform == "win32" and "tmp_path" in request.fixturenames:
        from sshtune.platform.windows.acl import drop_owner_rights

        drop_owner_rights(request.getfixturevalue("tmp_path"))
    yield


@pytest.fixture(autouse=True)
def _private_data_folder(tmp_path_factory, monkeypatch):
    """Backups and other data a test makes go to a folder of its own,
    never the user's."""
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path_factory.mktemp("xdg-data")))
