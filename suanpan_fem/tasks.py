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

"""Validation, input preparation and result import for suanPan analyses.

Everything in this module touches the FreeCAD document and must therefore run
on the main thread.  :mod:`suanpan_fem.runner` only adds the process handling
around these functions.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import FreeCAD
from femmesh.meshsetsgetter import MeshSetsGetter
from femtools import femutils, membertools

from .binary import BinaryLocator
from .constants import INPUT_FILE_NAME, LOG_FILE_NAME
from .errors import PluginError
from .loads import LoadCollector
from .materials import MaterialCollector
from .mesh import MeshConverter
from .results import ResultImporter
from .writer import InputWriter

_SUPPORTED_CONSTRAINTS = (
    "Fem::ConstraintFixed",
    "Fem::ConstraintForce",
    "Fem::ConstraintPressure",
    "Fem::ConstraintDisplacement",
)


def mesh_to_solve(analysis):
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


def validate(analysis, solver) -> list[str]:
    """Return every reason why *analysis* cannot run, if there is one."""

    if analysis is None:
        return ["The solver object must belong to a FEM analysis."]

    errors: list[str] = []
    mesh_object, message = mesh_to_solve(analysis)
    converter = None
    if mesh_object is None:
        errors.append(message)
    else:
        try:
            converter = MeshConverter(mesh_object.FemMesh)
            elements = converter.elements()
        except PluginError as error:
            errors.append(str(error))
        except Exception as error:  # malformed or unavailable mesh data
            errors.append(f"Could not read the mesh: {error}")
        else:
            if not elements:
                errors.append("The mesh contains no volume or face elements.")
            elif converter.is_shell and not membertools.get_several_member(
                analysis, "Fem::ElementGeometry2D"
            ):
                errors.append(
                    "Shell analyses require a Fem::ElementGeometry2D shell thickness object."
                )

    if not membertools.get_several_member(analysis, "App::MaterialObjectPython"):
        errors.append("Missing a material object. At least one material is required.")

    if solver.AnalysisType != "static":
        errors.append("Only static analyses are supported by the suanPan solver.")

    for obj in analysis.Group:
        if obj.isDerivedFrom("Fem::Constraint") and not any(
            obj.isDerivedFrom(constraint) for constraint in _SUPPORTED_CONSTRAINTS
        ):
            errors.append(
                f"Constraint {obj.Label} is not supported by the suanPan solver. "
                "Supported constraints are fixed, displacement, force and pressure."
            )

    binaries = BinaryLocator(solver)
    if binaries.find() is None:
        message = (
            "The suanPan executable could not be found. Set SUANPAN_BINARY, "
            "the solver BinaryPath property, or the FreeCAD preference "
            "Mod/Fem/suanPan/BinaryPath."
        )
        if binaries.last_problem:
            message = f"{message} ({binaries.last_problem})"
        errors.append(message)
    return errors


def prepare_input(analysis, solver, directory) -> Path:
    """Write a suanPan input deck for *analysis* and return its path."""

    directory = Path(directory)
    analysis.Document.recompute()

    mesh_object, message = mesh_to_solve(analysis)
    if mesh_object is None:
        raise PluginError(message)

    member = membertools.AnalysisMember(analysis)
    mesh_getter = MeshSetsGetter(analysis, solver, mesh_object, member)
    mesh_getter.get_mesh_sets()

    converter = MeshConverter(mesh_object.FemMesh)
    elements = converter.elements()
    material_type = "Elastic2D" if converter.is_shell else "Elastic3D"
    materials = MaterialCollector(
        member, mesh_getter, [item.tag for item in elements], material_type
    ).collect()
    load_case = LoadCollector(member, mesh_getter).collect()

    directory.mkdir(parents=True, exist_ok=True)
    clean_old_results(directory)

    input_path = directory / INPUT_FILE_NAME
    InputWriter(input_path, converter, materials, load_case).write()
    return input_path


def import_results(analysis, solver, directory):
    """Create a FreeCAD result object from the suanPan VTK output."""

    preferences = FreeCAD.ParamGet("User parameter:BaseApp/Preferences/Mod/Fem/General")
    if not preferences.GetBool("KeepResultsOnReRun", False):
        _purge_results(analysis)

    mesh_object, message = mesh_to_solve(analysis)
    if mesh_object is None:
        raise PluginError(message)
    return ResultImporter(analysis, solver, Path(directory), mesh_object).import_results()


def clean_old_results(directory) -> None:
    """Remove suanPan output of a previous run so results are unambiguous."""

    directory = Path(directory)
    for path in directory.glob("R*-*.vtm"):
        path.unlink(missing_ok=True)
    for path in directory.glob("R*-*"):
        if path.is_dir():
            shutil.rmtree(path, ignore_errors=True)
    (directory / LOG_FILE_NAME).unlink(missing_ok=True)


def _purge_results(analysis) -> None:
    for member in membertools.get_member(analysis, "Fem::FemResultObject"):
        if member.Mesh and femutils.is_of_type(member.Mesh, "Fem::MeshResult"):
            analysis.Document.removeObject(member.Mesh.Name)
        analysis.Document.removeObject(member.Name)
    analysis.Document.recompute()
