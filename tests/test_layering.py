"""Architectural import-boundary checks."""

from __future__ import annotations

import ast
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "suanpan_fem"

_FORBIDDEN = {
    "framework": ("FreeCAD", "FreeCADGui", "PySide2", "PySide6", "PyQt5", "PyQt6", "vtk"),
    "catalog": ("FreeCAD", "FreeCADGui", "PySide2", "PySide6", "PyQt5", "PyQt6", "vtk"),
    "adapters/suanpan": ("FreeCAD", "FreeCADGui", "PySide2", "PySide6", "PyQt5", "PyQt6"),
    "adapters/vtk": ("FreeCAD", "FreeCADGui", "PySide2", "PySide6", "PyQt5", "PyQt6"),
}


def _modules(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module:
            modules.add(node.module)
    return modules


def test_lower_layers_do_not_import_host_gui_or_vtk() -> None:
    problems: list[str] = []
    for layer, forbidden in _FORBIDDEN.items():
        root = PACKAGE / layer
        for path in sorted(root.rglob("*.py")):
            for module in _modules(path):
                if any(module == name or module.startswith(f"{name}.") for name in forbidden):
                    problems.append(f"{path.relative_to(PACKAGE)} imports {module}")
    assert problems == []


def test_framework_and_catalog_do_not_import_adapters_or_gui() -> None:
    problems: list[str] = []
    for layer in ("framework", "catalog"):
        for path in sorted((PACKAGE / layer).rglob("*.py")):
            for module in _modules(path):
                if module == "adapters" or module.startswith("adapters."):
                    problems.append(f"{path.relative_to(PACKAGE)} imports {module}")
                if module == "gui" or module.startswith("gui."):
                    problems.append(f"{path.relative_to(PACKAGE)} imports {module}")
    assert problems == []


def test_framework_imports_without_loading_catalog() -> None:
    # Use a fresh interpreter since other tests import the default catalog at collection.
    import subprocess
    import sys

    subprocess.run(
        [
            sys.executable,
            "-c",
            """
import importlib
import pkgutil
import sys
import suanpan_fem.framework as framework

for module in pkgutil.walk_packages(framework.__path__, framework.__name__ + "."):
    importlib.import_module(module.name)
assert "suanpan_fem.catalog" not in sys.modules
""",
        ],
        cwd=PACKAGE.parent,
        check=True,
    )
