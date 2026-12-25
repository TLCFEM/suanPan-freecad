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
        return bool(FreeCADGui.Selection.getSelection())

    def Activated(self):
        from femsolver import run

        selection = FreeCADGui.Selection.getSelection()
        solver_object = next(
            (
                obj
                for obj in selection
                if getattr(getattr(obj, "Proxy", None), "Type", None) == "Fem::Solver_suanPan"
            ),
            None,
        )
        if solver_object is None:
            QtGui.QMessageBox.warning(
                FreeCADGui.getMainWindow(),
                "suanPan",
                "Select a suanPan solver object first.",
            )
            return
        run.run_fem_solver(solver_object)


class suanPanWorkbench(FreeCADGui.Workbench):
    """Minimal workbench exposing the suanPan commands."""

    MenuText = "suanPan"
    ToolTip = "suanPan finite element solver"
    Icon = ICON

    def Initialize(self):
        self.appendToolbar("suanPan", ["suanPan_CreateSolver", "suanPan_Run"])
        self.appendMenu("suanPan", ["suanPan_CreateSolver", "suanPan_Run"])

    def Activated(self):
        pass

    def Deactivated(self):
        pass

    def GetClassName(self):
        return "Gui::PythonWorkbench"


def register():
    FreeCADGui.addCommand("suanPan_CreateSolver", CreateSolverCommand())
    FreeCADGui.addCommand("suanPan_Run", RunSolverCommand())
    FreeCADGui.addWorkbench(suanPanWorkbench())
