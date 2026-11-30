"""What the package may import: nothing of SSH Pilot anywhere, and no GTK
in the core (it must run headless: CLI, CI, tests)."""
from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "sshtune"
GUI_MODULES = {"gi", "gi.repository"}


def _imports(path: Path):
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            yield node.module


def test_nothing_imports_sshpilot():
    offenders = [
        f"{path.relative_to(PACKAGE)}: {name}"
        for path in PACKAGE.rglob("*.py")
        for name in _imports(path)
        if name == "sshpilot" or name.startswith("sshpilot.")
    ]
    assert offenders == []


def test_core_has_no_gtk():
    offenders = [
        f"{path.relative_to(PACKAGE)}: {name}"
        for folder in ("core", "platform")
        for path in (PACKAGE / folder).rglob("*.py")
        for name in _imports(path)
        if name in GUI_MODULES or name.startswith("gi.")
    ]
    for name in ("models.py", "errors.py", "backend.py", "settings.py", "i18n.py"):
        offenders += [f"{name}: {imp}" for imp in _imports(PACKAGE / name)
                      if imp in GUI_MODULES or imp.startswith("gi.")]
    assert offenders == []


def test_core_does_not_import_the_gui():
    offenders = []
    for path in (PACKAGE / "core").rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level and (node.module or "").startswith("gtk"):
                offenders.append(str(path.relative_to(PACKAGE)))
    assert offenders == []
