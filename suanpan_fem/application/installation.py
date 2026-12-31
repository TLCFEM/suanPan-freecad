"""Choose and verify the suanPan installation used by FreeCAD."""

from __future__ import annotations

from collections.abc import Callable
from tempfile import TemporaryDirectory

from ..adapters.freecad.preferences import executable_preference, set_executable_preference
from ..adapters.suanpan.discovery import ProbeError, find_executable, probe_executable
from ..adapters.suanpan.smoke import verify_executable
from ..adapters.vtk.reader import VtkXmlReader
from ..framework.diagnostics import Diagnostic

__all__ = [
    "check_installation",
    "configured_executable",
    "discover_executable",
    "is_usable_executable",
    "select_executable",
]


def configured_executable(solver: object | None) -> str | None:
    """Prefer the document setting over the user's FreeCAD preference."""
    return str(getattr(solver, "Executable", "") or "").strip() or executable_preference()


def discover_executable(solver: object | None) -> str | None:
    """Locate the configured program, falling back to the environment and PATH."""
    return find_executable(configured_executable(solver))


def is_usable_executable(path: str | None) -> bool:
    """Check whether the program reports VTK support."""
    if not path:
        return False
    try:
        return probe_executable(path).vtk
    except ProbeError:
        return False


def select_executable(
    solver: object | None, prompt: Callable[[str | None], str | None]
) -> str | None:
    """Use discovery first, then ask for a validated replacement and remember the choice."""
    configured = configured_executable(solver)
    candidate = find_executable(configured)
    if is_usable_executable(candidate):
        return candidate
    selected = prompt(candidate or configured)
    if selected is not None:
        if solver is None:
            set_executable_preference(selected)
        else:
            solver.Executable = selected
    return selected


def check_installation(executable: str) -> tuple[Diagnostic, ...]:
    """Run a disposable analysis and verify its VTK output before removing the files."""
    with TemporaryDirectory(prefix="suanpan-smoke-") as directory:
        return verify_executable(executable, VtkXmlReader(), directory)
