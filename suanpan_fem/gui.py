# Copyright (C) 2017-2027 Theodore Chang
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""FreeCAD GUI integration for the suanPan solver."""

from __future__ import annotations

from pathlib import Path

import FreeCAD
import FreeCADGui
from PySide import QtGui

ICON = str(Path(__file__).resolve().parents[1] / "Resources" / "icons" / "suanPan.svg")


def _active_analysis(document):
    try:
        import FemGui

        analysis = FemGui.getActiveAnalysis()
        if analysis is not None:
            return analysis
    except Exception:
        pass

    for obj in document.Objects:
        if obj.isDerivedFrom("Fem::FemAnalysis"):
            return obj
    return None


def _parent_analysis(obj):
    for parent in obj.InList:
        if parent.isDerivedFrom("Fem::FemAnalysis"):
            return parent
    return None


def _selected_suanpan_solver():
    for obj in FreeCADGui.Selection.getSelection():
        if getattr(getattr(obj, "Proxy", None), "Type", None) == "Fem::Solver_suanPan":
            return obj
    return None


def _activate_parent_analysis(solver_object):
    """Make the analysis containing *solver_object* the active FEM analysis."""

    analysis = _parent_analysis(solver_object)
    if analysis is None:
        return
    try:
        import FemGui

        FemGui.setActiveAnalysis(analysis)
    except Exception:
        pass


class _SolverSelectionObserver:
    """Keep the parent analysis active when a suanPan solver is selected."""

    def addSelection(self, document, object_name, subelement, position):
        doc = FreeCAD.getDocument(document)
        if doc is None:
            return
        obj = doc.getObject(object_name)
        if obj is None:
            return
        if getattr(getattr(obj, "Proxy", None), "Type", None) == "Fem::Solver_suanPan":
            _activate_parent_analysis(obj)


_SELECTION_OBSERVER = _SolverSelectionObserver()


class CreateSolverCommand:
    """Create a suanPan solver and add it to the active analysis."""

    def GetResources(self):
        return {
            "MenuText": "Create suanPan solver",
            "ToolTip": "Create a suanPan static analysis solver",
            "Pixmap": ICON,
        }

    def IsActive(self):
        return FreeCAD.ActiveDocument is not None

    def Activated(self):
        from . import solver

        document = FreeCAD.ActiveDocument
        analysis = _active_analysis(document)
        if analysis is None:
            QtGui.QMessageBox.warning(
                FreeCADGui.getMainWindow(),
                "suanPan",
                "Create or activate a FEM analysis first.",
            )
            return

        solver_object = solver.makeSolver(document)
        analysis.addObject(solver_object)
        document.recompute()
        FreeCADGui.Selection.clearSelection()
        FreeCADGui.Selection.addSelection(solver_object)


class RunSolverCommand:
    """Run the selected suanPan solver."""

    def GetResources(self):
        return {
            "MenuText": "Run suanPan",
            "ToolTip": "Run the selected suanPan solver",
            "Pixmap": ICON,
        }

    def IsActive(self):
        return _selected_suanpan_solver() is not None

    def Activated(self):
        from . import runner

        solver_object = _selected_suanpan_solver()
        if solver_object is None:
            QtGui.QMessageBox.warning(
                FreeCADGui.getMainWindow(),
                "suanPan",
                "Select a suanPan solver object first.",
            )
            return
        _activate_parent_analysis(solver_object)
        runner.run_solver(solver_object)


class ShowStatusCommand:
    """Show or hide the suanPan backend status panel."""

    def GetResources(self):
        return {
            "MenuText": "suanPan status",
            "ToolTip": "Show the suanPan backend status and run log",
            "Pixmap": ICON,
        }

    def IsActive(self):
        return FreeCAD.GuiUp

    def Activated(self):
        from . import statusgui

        statusgui.show_status_panel(toggle=True)


class suanPanWorkbench(FreeCADGui.Workbench):
    """Minimal workbench exposing the suanPan commands."""

    MenuText = "suanPan"
    ToolTip = "suanPan finite element solver"
    Icon = ICON

    def Initialize(self):
        self.appendToolbar("suanPan", ["suanPan_CreateSolver", "suanPan_Run", "suanPan_Status"])
        self.appendMenu("suanPan", ["suanPan_CreateSolver", "suanPan_Run", "suanPan_Status"])

    def Activated(self):
        pass

    def Deactivated(self):
        pass

    def GetClassName(self):
        return "Gui::PythonWorkbench"


def register():
    FreeCADGui.addCommand("suanPan_CreateSolver", CreateSolverCommand())
    FreeCADGui.addCommand("suanPan_Run", RunSolverCommand())
    FreeCADGui.addCommand("suanPan_Status", ShowStatusCommand())
    FreeCADGui.addWorkbench(suanPanWorkbench())
    FreeCADGui.Selection.addObserver(_SELECTION_OBSERVER)
    from . import statusgui

    statusgui.register()
