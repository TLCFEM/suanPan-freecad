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

"""FreeCAD FEM task lifecycle for the suanPan solver."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import FreeCAD
from femmesh.meshsetsgetter import MeshSetsGetter
from femsolver import run
from femtools import femutils, membertools

from .binary import BinaryLocator
from .errors import PluginError
from .loads import LoadCollector
from .materials import MaterialCollector
from .mesh import MeshConverter
from .results import ResultImporter, find_latest_result_file
from .writer import InputWriter

_INPUT_FILE_NAME = "model"
_SUPPORTED_CONSTRAINTS = (
    "Fem::ConstraintFixed",
    "Fem::ConstraintForce",
    "Fem::ConstraintPressure",
)


def _mesh_to_solve(analysis):
    """Return ``(mesh_object, message)`` across FreeCAD API versions.

    FreeCAD 26.3 raises ``FreeCAD.Base.FreeCADError`` when the analysis does
    not contain exactly one mesh.  Older releases returned either the mesh
    object directly or an ``(object, message)`` tuple.
    """

    try:
        result = membertools.get_mesh_to_solve(analysis)
    except Exception as error:  # no stable cross-version exception class
        return None, str(error) or "FEM: no mesh object found in analysis."
    if isinstance(result, tuple):
        return result
    if result is None:
        return None, "FEM: no mesh object found in analysis."
    return result, ""


class Check(run.Check):
    """Validate that the model can be processed by the suanPan backend."""

    def run(self):
        self.pushStatus("Checking analysis member...\n")
        if not self.check_mesh_exists():
            return
        if not self.check_material_exists():
            return

        if self.solver.AnalysisType != "static":
            self.report.error("Only static analyses are supported by the suanPan solver.")
            self.fail()
            return

        if not self._check_bulk_elements():
            return
        if not self._check_constraints():
            return
        if not self._check_binary():
            return

    def _check_bulk_elements(self):
        mesh_object, message = _mesh_to_solve(self.analysis)
        if mesh_object is None:
            self.report.error(message)
            self.fail()
            return False
        try:
            elements = MeshConverter(mesh_object.FemMesh).elements()
        except PluginError as error:
            self.report.error(str(error))
            self.fail()
            return False
        if not elements:
            self.report.error("The mesh contains no volume elements.")
            self.fail()
            return False
        return True

    def _check_constraints(self):
        for obj in self.analysis.Group:
            if not obj.isDerivedFrom("Fem::Constraint"):
                continue
            if any(obj.isDerivedFrom(constraint) for constraint in _SUPPORTED_CONSTRAINTS):
                continue
            self.report.error(
                f"Constraint {obj.Label} is not supported by the suanPan solver. "
                "Supported constraints are fixed, force and pressure."
            )
            self.fail()
            return False
        return True

    def _check_binary(self):
        binary = BinaryLocator(self.solver).find()
        if binary is None:
            self.report.error(
                "The suanPan executable could not be found. Set SUANPAN_BINARY, "
                "the solver BinaryPath property, or the FreeCAD preference "
                "Mod/Fem/suanPan/BinaryPath."
            )
            self.fail()
            return False
        self.pushStatus(f"Using suanPan executable: {binary}\n")
        return True


class Prepare(run.Prepare):
    """Convert the FreeCAD analysis into a suanPan input deck."""

    def run(self):
        self.pushStatus("Preparing suanPan input...\n")
        try:
            self._prepare()
        except Exception as error:
            self.report.error(f"Failed to prepare suanPan input: {error}")
            self.fail()

    def _prepare(self):
        document = self.analysis.Document
        document.recompute()

        mesh_object, message = _mesh_to_solve(self.analysis)
        if mesh_object is None:
            raise PluginError(message)

        member = membertools.AnalysisMember(self.analysis)
        mesh_getter = MeshSetsGetter(self.analysis, self.solver, mesh_object, member)
        mesh_getter.get_mesh_sets()

        converter = MeshConverter(mesh_object.FemMesh)
        elements = converter.elements()
        materials = MaterialCollector(
            member, mesh_getter, [item.tag for item in elements]
        ).collect()
        load_case = LoadCollector(member, mesh_getter).collect()

        directory = Path(self.directory)
        directory.mkdir(parents=True, exist_ok=True)
        self._clean_old_results(directory)

        input_path = directory / f"{_INPUT_FILE_NAME}.supan"
        InputWriter(input_path, converter, materials, load_case).write()
        self.pushStatus(f"Wrote {input_path.name} with {len(elements)} element(s).\n")

    @staticmethod
    def _clean_old_results(directory: Path):
        for path in directory.glob("R*-*.vtm"):
            path.unlink(missing_ok=True)
        for path in directory.glob("R*-*"):
            if path.is_dir():
                shutil.rmtree(path, ignore_errors=True)
        (directory / "suanpan.log").unlink(missing_ok=True)


class Solve(run.Solve):
    """Run the suanPan executable in the working directory."""

    def run(self):
        self.pushStatus("Executing suanPan...\n")
        binary = BinaryLocator(self.solver).find()
        if binary is None:
            self.report.error("The suanPan executable could not be found.")
            self.fail()
            return

        command = [str(binary), "-nc", "-f", f"{_INPUT_FILE_NAME}.supan"]
        try:
            self._process = subprocess.Popen(
                command,
                cwd=self.directory,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as error:
            self.report.error(f"Could not start suanPan: {error}")
            self.fail()
            return
        self.signalAbort.add(self._process.terminate)
        try:
            output, _ = self._process.communicate()
        finally:
            self.signalAbort.remove(self._process.terminate)

        if self.aborted:
            return

        (Path(self.directory) / "suanpan.log").write_text(output or "", encoding="utf-8")
        for line in (output or "").splitlines():
            if "[ERROR]" in line or "[FATAL]" in line:
                self.report.error(line)

        if self._process.returncode != 0:
            self.report.error(f"suanPan exited with code {self._process.returncode}.")
            self.fail()
            return
        if "[ERROR]" in (output or "") or "[FATAL]" in (output or ""):
            self.fail()
            return

        if not self._results_exist():
            self.report.error("suanPan finished without writing displacement and stress results.")
            self.fail()

    def _results_exist(self) -> bool:
        directory = Path(self.directory)
        return (
            find_latest_result_file(directory, 1, "U") is not None
            and find_latest_result_file(directory, 2, "S") is not None
        )


class Results(run.Results):
    """Import the final suanPan VTK records as FreeCAD result objects."""

    def run(self):
        preferences = FreeCAD.ParamGet("User parameter:BaseApp/Preferences/Mod/Fem/General")
        if not preferences.GetBool("KeepResultsOnReRun", False):
            self._purge_results()

        self.pushStatus("Importing suanPan results...\n")
        mesh_object, message = _mesh_to_solve(self.analysis)
        if mesh_object is None:
            self.report.error(message)
            self.fail()
            return

        try:
            importer = ResultImporter(self.analysis, self.solver, Path(self.directory), mesh_object)
            result = importer.import_results()
        except Exception as error:
            self.report.error(f"Failed to import suanPan results: {error}")
            self.fail()
            return

        self.pushStatus(f"Created result object {result.Name}.\n")

    def _purge_results(self):
        self.pushStatus("Purging existing results...\n")
        for member in membertools.get_member(self.analysis, "Fem::FemResultObject"):
            if member.Mesh and femutils.is_of_type(member.Mesh, "Fem::MeshResult"):
                self.analysis.Document.removeObject(member.Mesh.Name)
            self.analysis.Document.removeObject(member.Name)
        self.analysis.Document.recompute()
