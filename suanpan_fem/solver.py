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

"""FreeCAD solver object for suanPan."""

from __future__ import annotations

from femsolver import solverbase
from femtools import femutils

ANALYSIS_TYPES = ["static"]


class _SolverProperties:
    """Properties shared by the solver proxy and restored documents."""

    def add_attributes(self, obj):
        if not hasattr(obj, "AnalysisType"):
            obj.addProperty(
                "App::PropertyEnumeration",
                "AnalysisType",
                "Fem",
                "Type of the analysis",
                locked=True,
            )
            obj.AnalysisType = ANALYSIS_TYPES
            obj.AnalysisType = ANALYSIS_TYPES[0]

        if not hasattr(obj, "BinaryPath"):
            obj.addProperty(
                "App::PropertyString",
                "BinaryPath",
                "Fem",
                "Path to the suanPan executable; empty means automatic discovery",
                locked=True,
            )
            obj.BinaryPath = ""

    def on_restore_of_document(self, obj):
        self.add_attributes(obj)
        previous = obj.AnalysisType
        obj.AnalysisType = ANALYSIS_TYPES
        obj.AnalysisType = previous if previous in ANALYSIS_TYPES else ANALYSIS_TYPES[0]


class Proxy(solverbase.Proxy, _SolverProperties):
    """``Fem::Solver_suanPan`` proxy."""

    Type = "Fem::Solver_suanPan"

    def __init__(self, obj):
        super().__init__(obj)
        obj.Proxy = self
        self.add_attributes(obj)

    def onDocumentRestored(self, obj):
        self.on_restore_of_document(obj)

    def isSupported(self, equation):
        return False

    def editSupported(self):
        return False

    def execute(self, obj):
        return


class ViewProxy(solverbase.ViewProxy):
    """View provider proxy for the suanPan solver."""

    def setEdit(self, vobj, mode=0):
        # The solver runs from the Run command and has no legacy Machine task
        # panel to show when the object is double-clicked.
        return False


def makeSolver(doc, name="Solver_suanPan"):
    """Create a suanPan solver object in *doc*."""

    return femutils.createObject(doc, name, Proxy, ViewProxy)


def create(doc, name="Solver_suanPan"):
    """Backwards compatible alias for :func:`makeSolver`."""

    return makeSolver(doc, name)


from . import runner as _runner  # noqa: E402

# Loading the solver (new document or restored proxy) is also the moment to
# teach FreeCAD's generic Run command about the non-blocking suanPan runner.
_runner.install()
