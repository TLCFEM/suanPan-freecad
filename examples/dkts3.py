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

"""Revolved shell example solved with the FreeCAD FEM suanPan plugin.

Run headlessly with::

    freecadcmd examples/dkts3.py

The model reproduces suanPan's ``Example/Misc/DKTS3`` shell benchmark using
CAD geometry.  A planar profile in the XY plane is sketched and revolved by
270 degrees around the negative Y axis to form the shell.  The revolved
surface is meshed by Gmsh into triangular face elements which are written as
``DKTS3`` shell elements with an ``Elastic2D`` plane-stress material and a
shell thickness of ``0.01 mm``.  The profile at the 0 degree end is fixed and
the outer cylinder edge at the 270 degree end is prescribed a Z displacement
of ``-5 mm``.  The result object contains displacements and the 2D shell
stress components read from suanPan's VTK visualisation output.

To only build the analysis and save it without running suanPan, pass
``--model-only`` and optionally an output path::

    freecadcmd examples/dkts3.py --pass --model-only
    freecadcmd examples/dkts3.py --pass --model-only /tmp/dkts3.FCStd
"""

from __future__ import annotations

import math
import sys
import tempfile
from pathlib import Path

import FreeCAD as App
import ObjectsFem
import Part
from femmesh.gmshtools import GmshTools
from FreeCAD import Vector

# Make the plugin importable both from a checkout and from a FreeCAD Mod
# directory without requiring an installation step.
_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_ROOT))

from suanpan_fem import runner, solver, status  # noqa: E402

MESH_SIZE = 0.5
THICKNESS = 0.01
OUTER_RADIUS = 20.0
PROFILE_TOLERANCE = 1e-5


def _profile_points() -> dict[str, Vector]:
    return {
        "inner_low": Vector(10, -10, 0),
        "inner_bottom": Vector(15, -5, 0),
        "inner_mid": Vector(15, 0, 0),
        "inner_top": Vector(15, 5, 0),
        "inner_high": Vector(10, 10, 0),
        "outer_bottom": Vector(20, -5, 0),
        "outer_mid": Vector(20, 0, 0),
        "outer_top": Vector(20, 5, 0),
        "rim_bottom": Vector(25, -5, 0),
        "rim_top": Vector(25, 5, 0),
    }


def build_geometry(document):
    """Create the 2D profile sketch and revolve it by 270 degrees."""

    sketch = document.addObject("Sketcher::SketchObject", "Profile")
    points = _profile_points()
    segments = (
        ("inner_low", "inner_bottom"),
        ("inner_bottom", "inner_mid"),
        ("inner_mid", "inner_top"),
        ("inner_top", "inner_high"),
        ("inner_mid", "outer_mid"),
        ("outer_bottom", "outer_mid"),
        ("outer_mid", "outer_top"),
        ("outer_bottom", "rim_bottom"),
        ("outer_top", "rim_top"),
    )
    for start, end in segments:
        sketch.addGeometry(Part.LineSegment(points[start], points[end]), False)

    arc = Part.ArcOfCircle(
        Part.Circle(Vector(25, 0, 0), Vector(0, 0, 1), 5),
        -math.pi / 2,
        math.pi / 2,
    )
    sketch.addGeometry(arc, False)
    document.recompute()

    revolution = document.addObject("Part::Revolution", "Revolution")
    revolution.Source = sketch
    revolution.Axis = Vector(0, -1, 0)
    revolution.Base = Vector(0, 0, 0)
    revolution.Angle = 270
    revolution.Solid = False
    document.recompute()
    if not revolution.Shape.isValid() or len(revolution.Shape.Faces) != 10:
        raise RuntimeError("The revolved shell geometry could not be created")
    return sketch, revolution


def _constraint_edges(shape) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Return the fixed profile edges and the displaced outer cylinder edges."""

    fixed_edges: list[str] = []
    displacement_edges: list[str] = []
    for index, edge in enumerate(shape.Edges, start=1):
        if len(edge.Vertexes) != 2:
            continue
        endpoints = [vertex.Point for vertex in edge.Vertexes]
        if all(abs(point.z) <= PROFILE_TOLERANCE and point.x > 0 for point in endpoints):
            fixed_edges.append(f"Edge{index}")
        if all(
            abs(point.x) <= PROFILE_TOLERANCE
            and abs(point.z + OUTER_RADIUS) <= PROFILE_TOLERANCE
            and -5.0 - PROFILE_TOLERANCE <= point.y <= 5.0 + PROFILE_TOLERANCE
            for point in endpoints
        ):
            displacement_edges.append(f"Edge{index}")

    if not fixed_edges:
        raise RuntimeError("No revolution edges were found for the fixed profile")
    if not displacement_edges:
        raise RuntimeError("No outer cylinder edges were found for the displacement")
    return tuple(fixed_edges), tuple(displacement_edges)


def build_mesh(document, revolution):
    """Mesh the revolved shell with triangular face elements."""

    mesh_object = ObjectsFem.makeMeshGmsh(document, "Mesh")
    mesh_object.Shape = revolution
    mesh_object.ElementOrder = "1st"
    mesh_object.ElementDimension = "2D"
    mesh_object.CharacteristicLengthMax = f"{MESH_SIZE} mm"
    mesh_object.CharacteristicLengthMin = f"{MESH_SIZE / 2} mm"
    document.recompute()

    gmsh = GmshTools(mesh_object)
    gmsh.prepare()
    error = gmsh.run_gmsh_with_geo()
    if error:
        raise RuntimeError(f"Gmsh failed to mesh the revolved shell: {error}")
    gmsh.read_and_set_new_mesh()
    document.recompute()
    if not mesh_object.FemMesh.Faces:
        raise RuntimeError("The meshed shell contains no triangular face elements")
    return mesh_object


def build_analysis(document, revolution, mesh_object):
    material = ObjectsFem.makeMaterialSolid(document, "Material")
    material.Material = {
        "Name": "Elastic2D",
        "YoungsModulus": "100000 MPa",
        "PoissonRatio": "0.2",
        "Density": "0 t/mm^3",
    }

    thickness = ObjectsFem.makeElementGeometry2D(document, THICKNESS, "Thickness")

    fixed_edges, displacement_edges = _constraint_edges(revolution.Shape)

    fixed = ObjectsFem.makeConstraintFixed(document, "Fixed")
    fixed.References = [(revolution, fixed_edges)]

    displacement = ObjectsFem.makeConstraintDisplacement(document, "EndDisplacement")
    displacement.References = [(revolution, displacement_edges)]
    displacement.zFree = False
    displacement.zDisplacement = "-5 mm"

    analysis = ObjectsFem.makeAnalysis(document, "Analysis")
    solver_object = solver.makeSolver(document, "Solver_suanPan")

    for obj in (
        mesh_object,
        material,
        thickness,
        fixed,
        displacement,
        solver_object,
    ):
        analysis.addObject(obj)

    document.recompute()
    return analysis, solver_object


def build_document(document_name: str = "suanpan_dkts3"):
    """Create the complete analysis document without running the solver."""

    document = App.newDocument(document_name)
    _, revolution = build_geometry(document)
    mesh_object = build_mesh(document, revolution)
    analysis, solver_object = build_analysis(document, revolution, mesh_object)
    return document, revolution, mesh_object, analysis, solver_object


def save_model_only(arguments: list[str]) -> int:
    """Save the uncomputed analysis document and return an exit code."""

    if len(arguments) > 1:
        print("Usage: dkts3.py --model-only [OUTPUT.FCStd]", file=sys.stderr)
        return 2

    target = (
        Path(arguments[0]) if arguments else Path(__file__).with_name("dkts3_uncomputed.FCStd")
    ).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    document, *_ = build_document()
    document.saveAs(str(target))
    print(f"Saved uncomputed document: {target}")
    return 0


def main(arguments: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if arguments is None else arguments)
    if "--pass" in arguments:
        arguments = arguments[arguments.index("--pass") + 1 :]
    if "--model-only" in arguments:
        arguments.remove("--model-only")
        return save_model_only(arguments)

    document, _, _, analysis, solver_object = build_document()

    working_directory = Path(tempfile.gettempdir()) / "suanpan_fem_dkts3"
    working_directory.mkdir(parents=True, exist_ok=True)
    print(f"Working directory: {working_directory}")
    print(f"Solver object: {solver_object.Name}")
    print(f"Analysis: {analysis.Name}")
    print(status.describe_backend(solver_object))

    runner.run_solver(solver_object, working_dir=str(working_directory))

    run_status = status.current() or status.for_solver(solver_object)
    print(run_status.describe())

    results = [obj for obj in document.Objects if obj.isDerivedFrom("Fem::FemResultObject")]
    if not results:
        print("No result object was created; see the messages above.", file=sys.stderr)
        return 1

    result = results[0]
    stats = result.Stats
    print(f"Result object: {result.Name}")
    print(f"Maximum displacement: {stats[7]:.6g} mm")
    print(f"Maximum von Mises stress: {stats[9]:.6g} MPa")

    saved = working_directory / "dkts3.FCStd"
    document.saveAs(str(saved))
    print(f"Saved document: {saved}")
    return 0


def _executed_as_script() -> bool:
    if __name__ == "__main__":
        return True
    if __name__ != Path(__file__).stem:
        return False
    return len(sys.argv) > 1 and Path(sys.argv[1]).resolve() == Path(__file__).resolve()


if _executed_as_script():
    _exit_code = main()
    sys.stdout.flush()
    raise SystemExit(_exit_code)
