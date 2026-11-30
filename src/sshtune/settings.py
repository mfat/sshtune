"""sshtune's own small preferences, kept as JSON in the config folder."""
from __future__ import annotations

import json
import logging
import os
import threading
from typing import Any

from .platform.fs import makedirs_private
from .platform.paths import get_config_dir

logger = logging.getLogger(__name__)


class Settings:
    def __init__(self, path=None) -> None:
        self._path = str(path or get_config_dir() / "settings.json")
        self._lock = threading.Lock()
        self._values: dict = {}
        try:
            with open(self._path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                self._values = loaded
        except FileNotFoundError:
            pass
        except (OSError, ValueError):
            logger.warning("Settings unreadable; starting from defaults", exc_info=True)

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock:
            return self._values.get(key, default)

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock:
            self._values[key] = value
            makedirs_private(os.path.dirname(self._path))
            temporary = self._path + ".tmp"
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(self._values, handle, indent=2, sort_keys=True)
            os.replace(temporary, self._path)
