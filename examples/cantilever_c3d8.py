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

"""Cantilever beam solved with the FreeCAD FEM suanPan plugin.

Run headlessly with::

    freecadcmd examples/cantilever_c3d8.py

The example builds a 40-element C3D8 mesh of a 100 x 10 x 10 mm cantilever,
fixes the face at ``x = 0``, applies 1000 N in ``-z`` at ``x = 100`` and runs
the complete FreeCAD FEM task lifecycle.  The resulting FreeCAD result object
contains displacements and stresses read from suanPan's VTK visualisation
output.  A precomputed document is committed as
``examples/cantilever_c3d8.FCStd``.

To only build the analysis and save it without running suanPan, pass
``--model-only`` and optionally an output path::

    freecadcmd examples/cantilever_c3d8.py --pass --model-only
    freecadcmd examples/cantilever_c3d8.py --pass --model-only /tmp/cantilever.FCStd
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

import Fem
import FreeCAD as App
import ObjectsFem

# Make the plugin importable both from a checkout and from a FreeCAD Mod
# directory without requiring an installation step.
_PLUGIN_ROOT = Path(__file__).resolve().parents[1]
if str(_PLUGIN_ROOT) not in sys.path:
    sys.path.insert(0, str(_PLUGIN_ROOT))

from suanpan_fem import runner, solver, status  # noqa: E402
from suanpan_fem.mesh import add_volume_in_abaqus_order  # noqa: E402

LENGTH = 100.0
WIDTH = 10.0
HEIGHT = 10.0
ELEMENTS_X = 10
ELEMENTS_Y = 2
ELEMENTS_Z = 2


def _node_tag(i: int, j: int, k: int) -> int:
    return 1 + i + (ELEMENTS_X + 1) * (j + (ELEMENTS_Y + 1) * k)


def build_mesh(document):
    box = document.addObject("Part::Box", "Cantilever")
    box.Length = LENGTH
    box.Width = WIDTH
    box.Height = HEIGHT
    document.recompute()

    mesh_object = ObjectsFem.makeMeshGmsh(document, "Mesh")
    femmesh = Fem.FemMesh()

    for k in range(ELEMENTS_Z + 1):
        for j in range(ELEMENTS_Y + 1):
            for i in range(ELEMENTS_X + 1):
                femmesh.addNode(
                    LENGTH * i / ELEMENTS_X,
                    WIDTH * j / ELEMENTS_Y,
                    HEIGHT * k / ELEMENTS_Z,
                    _node_tag(i, j, k),
                )

    element_tag = 1
    for k in range(ELEMENTS_Z):
        for j in range(ELEMENTS_Y):
            for i in range(ELEMENTS_X):
                abaqus_nodes = [
                    _node_tag(i, j, k),
                    _node_tag(i + 1, j, k),
                    _node_tag(i + 1, j + 1, k),
                    _node_tag(i, j + 1, k),
                    _node_tag(i, j, k + 1),
                    _node_tag(i + 1, j, k + 1),
                    _node_tag(i + 1, j + 1, k + 1),
                    _node_tag(i, j + 1, k + 1),
                ]
                add_volume_in_abaqus_order(femmesh, abaqus_nodes, element_tag)
                element_tag += 1

    mesh_object.FemMesh = femmesh
    mesh_object.Shape = box
    document.recompute()
    return box, mesh_object


def build_analysis(document, box, mesh_object):
    material = ObjectsFem.makeMaterialSolid(document, "Steel")
    material.Material = {
        "Name": "Steel",
        "YoungsModulus": "210000 MPa",
        "PoissonRatio": "0.3",
        "Density": "7.85e-9 t/mm^3",
    }

    fixed = ObjectsFem.makeConstraintFixed(document, "Fixed")
    fixed.References = [(box, ("Face1",))]

    force = ObjectsFem.makeConstraintForce(document, "TipForce")
    force.References = [(box, ("Face2",))]
    # FreeCAD resets ``DirectionVector`` to the referenced face normal during a
    # recompute.  A custom direction is therefore expressed by referencing an
    # edge; Edge5 is a vertical edge at x = LENGTH.  Reversed turns +z into -z.
    force.Direction = (box, ("Edge5",))
    force.Reversed = True
    force.Force = App.Units.Quantity("1000 N")

    analysis = ObjectsFem.makeAnalysis(document, "Analysis")
    solver_object = solver.makeSolver(document, "Solver_suanPan")

    for obj in (mesh_object, material, fixed, force, solver_object):
        analysis.addObject(obj)

    document.recompute()
    return analysis, solver_object


def build_document(document_name: str = "suanpan_cantilever"):
    """Create the complete analysis document without running the solver."""

    document = App.newDocument(document_name)
    box, mesh_object = build_mesh(document)
    analysis, solver_object = build_analysis(document, box, mesh_object)
    return document, box, mesh_object, analysis, solver_object


def save_model_only(arguments: list[str]) -> int:
    """Save the uncomputed analysis document and return an exit code."""

    if len(arguments) > 1:
        print("Usage: cantilever_c3d8.py --model-only [OUTPUT.FCStd]", file=sys.stderr)
        return 2

    target = (
        Path(arguments[0])
        if arguments
        else Path(__file__).with_name("cantilever_c3d8_uncomputed.FCStd")
    ).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)

    document, *_ = build_document()
    document.saveAs(str(target))
    print(f"Saved uncomputed document: {target}")
    return 0


def main(arguments: list[str] | None = None) -> int:
    arguments = list(sys.argv[1:] if arguments is None else arguments)
    # ``freecadcmd`` keeps its own arguments in ``sys.argv``; anything after
    # ``--pass`` is intended for the executed script.
    if "--pass" in arguments:
        arguments = arguments[arguments.index("--pass") + 1 :]
    if "--model-only" in arguments:
        arguments.remove("--model-only")
        return save_model_only(arguments)

    document, box, mesh_object, analysis, solver_object = build_document()

    working_directory = Path(tempfile.gettempdir()) / "suanpan_fem_cantilever"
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

    saved = working_directory / "cantilever_c3d8.FCStd"
    document.saveAs(str(saved))
    print(f"Saved document: {saved}")
    return 0


def _executed_as_script() -> bool:
    """Tell a direct ``freecadcmd`` run apart from a plain import.

    ``freecadcmd`` imports the script under its file stem instead of setting
    ``__name__`` to ``"__main__"``, so compare the module path with the script
    argument it was given.
    """

    if __name__ == "__main__":
        return True
    if __name__ != Path(__file__).stem:
        return False
    return len(sys.argv) > 1 and Path(sys.argv[1]).resolve() == Path(__file__).resolve()


if _executed_as_script():
    # Flush explicitly because FreeCAD may terminate the embedded interpreter
    # before standard output is flushed.
    _exit_code = main()
    sys.stdout.flush()
    raise SystemExit(_exit_code)
