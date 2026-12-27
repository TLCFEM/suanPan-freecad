"""FreeCAD commands that create a suanPan solver and drive analysis runs."""

from __future__ import annotations

from pathlib import Path

import FreeCAD
import FreeCADGui
from PySide6 import QtWidgets

from ..adapters.freecad.hostrun import analysis_of, solver_object
from ..adapters.freecad.solver import create as create_solver
from .status_panel import StatusPanel

__all__ = ["COMMANDS", "register"]

COMMANDS = (
    "SuanPan_CreateSolver",
    "SuanPan_Run",
    "SuanPan_Cancel",
    "SuanPan_Status",
)

ICON = str(Path(__file__).resolve().parents[1] / "resources" / "icons" / "suanpan.svg")


def _resources(menu: str, tooltip: str) -> dict[str, str]:
    return {"Pixmap": ICON, "MenuText": menu, "ToolTip": tooltip}


def _active_analysis() -> tuple[object | None, object | None]:
    document = FreeCAD.ActiveDocument
    if document is None:
        return None, None
    selection = FreeCADGui.Selection.getSelection()
    return document, analysis_of(document, selection[0] if selection else None)


def _panel(create: bool = False) -> StatusPanel | None:
    window = FreeCADGui.getMainWindow()
    panel = window.findChild(StatusPanel)
    if panel is None and create:
        panel = StatusPanel.show_panel()
    return panel


class CreateSolverCommand:
    """Create the suanPan solver object in the active analysis."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources("Create suanPan solver", "Add a suanPan solver to the active analysis")

    def IsActive(self) -> bool:
        """Return whether a document with an analysis is open."""
        return _active_analysis()[1] is not None

    def Activated(self) -> None:
        """Create or select the solver object."""
        document, analysis = _active_analysis()
        if document is None or analysis is None:
            return
        existing = solver_object(analysis)
        if existing is None:
            existing = create_solver(document)
            analysis.addObject(existing)
            document.recompute()
        FreeCADGui.Selection.clearSelection()
        FreeCADGui.Selection.addSelection(existing)


class RunCommand:
    """Run the active analysis with suanPan without blocking the GUI."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources("Run suanPan analysis", "Extract, solve, and publish the active analysis")

    def IsActive(self) -> bool:
        """Return whether a document with an analysis is open."""
        return _active_analysis()[1] is not None

    def Activated(self) -> None:
        """Start the run and show its progress in the status panel."""
        document, analysis = _active_analysis()
        if document is None or analysis is None:
            return
        panel = _panel(create=True)
        assert panel is not None
        if panel.busy:
            panel.show()
            panel.raise_()
            QtWidgets.QMessageBox.information(
                panel, "suanPan", "A suanPan run is already in progress."
            )
            return
        panel.show()
        panel.raise_()
        panel.start(document, analysis)


class CancelCommand:
    """Cancel the running suanPan process."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources("Cancel suanPan run", "Terminate the running suanPan process")

    def IsActive(self) -> bool:
        """Return whether a run is currently executing."""
        panel = _panel()
        return panel is not None and panel.busy

    def Activated(self) -> None:
        """Cancel the active run."""
        panel = _panel()
        if panel is not None:
            panel.cancel()


class StatusCommand:
    """Show or hide the suanPan status panel."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources("suanPan status", "Show the suanPan run status and output panel")

    def IsActive(self) -> bool:
        """Return whether the command is available."""
        return True

    def Activated(self) -> None:
        """Toggle the status panel visibility."""
        panel = _panel(create=True)
        assert panel is not None
        panel.setVisible(not panel.isVisible())


def register() -> None:
    """Register every suanPan command with the GUI once."""
    existing = set(FreeCADGui.listCommands())
    commands = {
        "SuanPan_CreateSolver": CreateSolverCommand(),
        "SuanPan_Run": RunCommand(),
        "SuanPan_Cancel": CancelCommand(),
        "SuanPan_Status": StatusCommand(),
    }
    for name in COMMANDS:
        if name not in existing:
            FreeCADGui.addCommand(name, commands[name])
