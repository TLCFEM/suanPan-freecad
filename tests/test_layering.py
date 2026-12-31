"""Architectural import-boundary checks."""

from __future__ import annotations

import ast
import subprocess
import sys
from importlib.util import resolve_name
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "suanpan_fem"

# The framework references catalog declarations in type annotations. The fresh
# interpreter check below separately guards the runtime dependency direction.
_ALLOWED = {
    "framework": ("suanpan_fem.framework", "suanpan_fem.catalog"),
    "catalog": ("suanpan_fem.catalog", "suanpan_fem.framework"),
    "adapters/suanpan": (
        "suanpan_fem.adapters.suanpan",
        "suanpan_fem.framework",
        "suanpan_fem.catalog",
    ),
    "adapters/hdf5": ("suanpan_fem.adapters.hdf5", "suanpan_fem.framework", "suanpan_fem.catalog"),
    "adapters/vtk": ("suanpan_fem.adapters.vtk", "suanpan_fem.framework", "vtk", "vtkmodules"),
}


def _modules(path: Path) -> set[str]:
    package = ".".join(path.parent.relative_to(PACKAGE.parent).parts)
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            base = resolve_name("." * node.level + (node.module or ""), package)
            modules.update(f"{base}.{alias.name}" for alias in node.names)
    return modules


def _matches(module: str, prefixes: tuple[str, ...]) -> bool:
    return any(module == name or module.startswith(f"{name}.") for name in prefixes)


def test_host_independent_layers_use_only_declared_dependencies() -> None:
    problems = []
    for layer, allowed in _ALLOWED.items():
        for path in sorted((PACKAGE / layer).rglob("*.py")):
            for module in sorted(_modules(path)):
                if module.partition(".")[0] in sys.stdlib_module_names:
                    continue
                if not _matches(module, allowed):
                    problems.append(f"{path.relative_to(PACKAGE)} imports {module}")
    assert problems == []


def test_gui_leaves_solver_and_result_adapters_to_application() -> None:
    forbidden = (
        "suanpan_fem.adapters.suanpan",
        "suanpan_fem.adapters.vtk",
        "suanpan_fem.adapters.hdf5",
        "vtk",
        "vtkmodules",
    )
    for path in sorted((PACKAGE / "gui").rglob("*.py")):
        for module in _modules(path):
            assert not _matches(module, forbidden), f"{path.name} imports {module}"


def test_framework_imports_without_loading_catalog() -> None:
    # Use a fresh interpreter since other tests import the default catalog at collection.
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
