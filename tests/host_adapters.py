"""Headless FreeCAD adapter checks for quadratic, shell, and model-space behavior.

Run this script with ``freecadcmd``::

    PYTHONPATH=/path/to/repo freecadcmd tests/host_adapters.py

It verifies solver properties, mesh extraction of quadratic and shell meshes, model-space
classification and plane-type injection, legacy face-mesh fallback, and native result publication
for six-, eight-, and twenty-node cells. The script prints ``HOST-ADAPTERS-OK`` on success.
"""

from __future__ import annotations

import hashlib
import json
import math
import sys
import tempfile
import traceback
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


def _check(condition: bool, message: str) -> None:
    if not condition:
        raise RuntimeError(message)


def _face_nodes(topology: str) -> list[tuple[float, float, float]]:
    if topology == "tria6":
        return [
            (0.0, 0.0, 0.0),
            (10.0, 0.0, 0.0),
            (0.0, 10.0, 0.0),
            (5.0, 0.0, 0.0),
            (5.0, 5.0, 0.0),
            (0.0, 5.0, 0.0),
        ]
    if topology == "quad4":
        return [
            (0.0, 0.0, 0.0),
            (10.0, 0.0, 0.0),
            (10.0, 10.0, 0.0),
            (0.0, 10.0, 0.0),
        ]
    if topology == "quad8":
        return [
            (0.0, 0.0, 0.0),
            (10.0, 0.0, 0.0),
            (10.0, 10.0, 0.0),
            (0.0, 10.0, 0.0),
            (5.0, 0.0, 0.0),
            (10.0, 5.0, 0.0),
            (5.0, 10.0, 0.0),
            (0.0, 5.0, 0.0),
        ]
    raise ValueError(topology)


def _hexa20_nodes() -> list[tuple[float, float, float]]:
    return [
        (0.0, 0.0, 0.0),
        (10.0, 0.0, 0.0),
        (10.0, 10.0, 0.0),
        (0.0, 10.0, 0.0),
        (0.0, 0.0, 10.0),
        (10.0, 0.0, 10.0),
        (10.0, 10.0, 10.0),
        (0.0, 10.0, 10.0),
        (5.0, 0.0, 0.0),
        (10.0, 5.0, 0.0),
        (5.0, 10.0, 0.0),
        (0.0, 5.0, 0.0),
        (5.0, 0.0, 10.0),
        (10.0, 5.0, 10.0),
        (5.0, 10.0, 10.0),
        (0.0, 5.0, 10.0),
        (0.0, 0.0, 5.0),
        (10.0, 0.0, 5.0),
        (10.0, 10.0, 5.0),
        (0.0, 10.0, 5.0),
    ]


def _fill_mesh(fem_mesh: object, points: list[tuple[float, float, float]]) -> list[int]:
    for node_id, (x, y, z) in enumerate(points, start=1):
        fem_mesh.addNode(x, y, z, node_id)
    return list(range(1, len(points) + 1))


def _face_document(
    topology: str,
    *,
    model_space: str | None,
    nlgeom: bool = False,
    legacy: bool = False,
) -> tuple[object, object]:
    import Fem
    import FreeCAD
    import ObjectsFem
    import Part
    from suanpan_fem.adapters.freecad.solver import create as create_solver

    document = FreeCAD.newDocument(f"Face_{topology}")
    plane = document.addObject("Part::Feature", "Plane")
    plane.Shape = Part.makePlane(10.0, 10.0)
    document.recompute()

    mesh = ObjectsFem.makeMeshGmsh(document, "Mesh")
    fem_mesh = Fem.FemMesh()
    connectivity = _fill_mesh(fem_mesh, _face_nodes(topology))
    fem_mesh.addFace(connectivity, 1)
    mesh.FemMesh = fem_mesh
    mesh.Shape = plane

    material = ObjectsFem.makeMaterialSolid(document, "Material")
    material.Material = {
        "Name": "Steel",
        "YoungsModulus": "210000 MPa",
        "PoissonRatio": "0.3",
    }
    material.References = []

    thickness = ObjectsFem.makeElementGeometry2D(document, 5.0, "Thickness")
    thickness.References = []

    fixed = ObjectsFem.makeConstraintFixed(document, "Fixed")
    fixed.References = [(plane, ("Face1",))]

    analysis = ObjectsFem.makeAnalysis(document, "Analysis")
    for obj in (mesh, material, thickness, fixed):
        analysis.addObject(obj)

    solver = create_solver(document, "SolverSuanPan")
    if legacy:
        solver.removeProperty("ModelSpace")
    elif model_space is not None:
        solver.ModelSpace = model_space
    solver.nlgeom = nlgeom
    analysis.addObject(solver)
    document.recompute()
    return document, analysis


def _volume_document(topology: str, *, model_space: str | None = None) -> tuple[object, object]:
    import Fem
    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.solver import create as create_solver

    document = FreeCAD.newDocument(f"Volume_{topology}")
    box = document.addObject("Part::Box", "Box")
    box.Length = 10.0
    box.Width = 10.0
    box.Height = 10.0
    document.recompute()

    mesh = ObjectsFem.makeMeshGmsh(document, "Mesh")
    fem_mesh = Fem.FemMesh()
    connectivity = _fill_mesh(fem_mesh, _hexa20_nodes())
    fem_mesh.addVolume(connectivity, 1)
    mesh.FemMesh = fem_mesh
    mesh.Shape = box

    material = ObjectsFem.makeMaterialSolid(document, "Material")
    material.Material = {
        "Name": "Steel",
        "YoungsModulus": "210000 MPa",
        "PoissonRatio": "0.3",
    }
    material.References = []

    analysis = ObjectsFem.makeAnalysis(document, "Analysis")
    for obj in (mesh, material):
        analysis.addObject(obj)

    solver = create_solver(document, "SolverSuanPan")
    if model_space is not None:
        solver.ModelSpace = model_space
    analysis.addObject(solver)
    document.recompute()
    return document, analysis


def _check_solver_properties() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.solver import create as create_solver

    document = FreeCAD.newDocument("SolverProperties")
    try:
        solver = create_solver(document, "SolverSuanPan")
        _check(solver.AnalysisType == "static", "unexpected default AnalysisType")
        _check(solver.ModelSpace == "3D", "ModelSpace must default to 3D")
        _check(solver.nlgeom is False, "nlgeom must default to False")
        _check(solver.Output == "U,S", "unexpected default Output request")
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_shell_and_quadratic_extraction() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot

    # Face quad4 under the default 3D model space is a shell with six active DOFs.
    document, analysis = _face_document("quad4", model_space="3D", nlgeom=True)
    try:
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "shell extraction diagnostics")
        _check(snapshot.mesh.dimension == 2, "face mesh must have dimension 2")
        _check(snapshot.mesh.cells[0].topology_key == "quad4", "unexpected shell topology")
        _check(snapshot.analysis.dimension == 3, "shell analysis must be 3D")
        _check(snapshot.analysis.nlgeom is True, "nlgeom was not extracted")
        _check(
            snapshot.supports[0].active_dofs == ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ"),
            "shell active DOFs are incomplete",
        )
        _check(
            tuple(item.dof for item in snapshot.supports[0].dofs)
            == ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ"),
            "shell fixed constraint lost rotational DOFs",
        )
        _check(
            "plane_type" not in snapshot.materials[0].parameters, "shell material got plane_type"
        )
        _check(len(snapshot.sections) == 1, "shell thickness was not extracted")
    finally:
        FreeCAD.closeDocument(document.Name)

    for model_space, expected in (("plane stress", 0), ("plane strain", 1)):
        document, analysis = _face_document("quad8", model_space=model_space)
        try:
            snapshot, diagnostics = extract_snapshot(document, analysis)
            errors = [item.render() for item in diagnostics if item.severity.value == "error"]
            _check(not errors, f"quad8 extraction failed: {errors}")
            cell = snapshot.mesh.cells[0]
            _check(cell.topology_key == "quad8", "quad8 mesh topology was not recognized")
            _check(cell.node_ids == tuple(str(i) for i in range(1, 9)), "quad8 order changed")
            _check(snapshot.analysis.dimension == 2, "membrane analysis must be 2D")
            _check(
                snapshot.materials[0].parameters["plane_type"] == expected,
                f"wrong plane_type for {model_space}",
            )
            _check(
                snapshot.supports[0].active_dofs == ("UX", "UY"),
                f"wrong membrane active DOFs for {model_space}",
            )
        finally:
            FreeCAD.closeDocument(document.Name)

    # A legacy solver without ModelSpace classifies a face mesh as plane-stress membrane.
    document, analysis = _face_document("tria6", model_space=None, legacy=True)
    try:
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "legacy extraction diagnostics")
        cell = snapshot.mesh.cells[0]
        _check(cell.topology_key == "tria6", "tria6 mesh topology was not recognized")
        _check(cell.node_ids == tuple(str(i) for i in range(1, 7)), "tria6 order changed")
        _check(snapshot.analysis.dimension == 2, "legacy face mesh must be 2D membrane")
        _check(
            snapshot.materials[0].parameters["plane_type"] == 0,
            "legacy face mesh must fall back to plane stress",
        )
        _check(
            snapshot.supports[0].active_dofs == ("UX", "UY"),
            "legacy face mesh must use membrane DOFs",
        )
    finally:
        FreeCAD.closeDocument(document.Name)

    # A quadratic volume mesh extracts as hexa20 without plane-type injection.
    document, analysis = _volume_document("hexa20")
    try:
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "hexa20 extraction diagnostics")
        cell = snapshot.mesh.cells[0]
        _check(cell.topology_key == "hexa20", "hexa20 mesh topology was not recognized")
        _check(cell.node_ids == tuple(str(i) for i in range(1, 21)), "hexa20 order changed")
        _check(snapshot.mesh.dimension == 3, "volume mesh must have dimension 3")
        _check(snapshot.analysis.dimension == 3, "solid analysis must be 3D")
        _check(
            "plane_type" not in snapshot.materials[0].parameters, "solid material got plane_type"
        )
    finally:
        FreeCAD.closeDocument(document.Name)

    # A plane model space is rejected for a volume mesh with a diagnostic.
    document, analysis = _volume_document("hexa20", model_space="plane stress")
    try:
        snapshot, diagnostics = extract_snapshot(document, analysis)
        codes = {item.code for item in diagnostics}
        _check("freecad.model_space.mesh" in codes, "inconsistent model space was not reported")
        _check(snapshot.analysis.dimension == 3, "inconsistent model space must keep solid 3D")
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_export_input() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.hostrun import export_model_input

    document, analysis = _volume_document("hexa20")
    try:
        with tempfile.TemporaryDirectory(prefix="suanpan-export-") as temporary:
            root = Path(temporary)
            file_target = root / "custom.supan"
            file_outcome = export_model_input(document, analysis, file_target)
            _check(file_outcome.succeeded, "file export reported failure")
            _check(file_outcome.input_path == file_target, "file export path changed")
            _check(file_outcome.manifest_path is None, "file export wrote a manifest")
            deck = file_target.read_text(encoding="utf-8")
            _check("element C3D20 " in deck, "exported deck lost the quadratic formulation")
            _check(str(root) not in deck, "exported deck contains an absolute temporary path")
            _check(file_outcome.compilation.deck == deck, "exported deck differs from compilation")

            folder_target = root / "exported"
            folder_outcome = export_model_input(document, analysis, folder_target)
            _check(folder_outcome.succeeded, "folder export reported failure")
            _check(
                folder_outcome.input_path == folder_target / "model.supan",
                "folder export deck has the wrong path",
            )
            _check(
                folder_outcome.manifest_path == folder_target / "manifest.json",
                "folder export manifest has the wrong path",
            )
            _check(
                folder_outcome.input_path.read_text(encoding="utf-8") == deck,
                "file and folder exports are not deterministic",
            )
            manifest = json.loads(folder_outcome.manifest_path.read_text(encoding="utf-8"))
            _check(manifest["input"]["filename"] == "model.supan", "manifest filename is wrong")
            _check(
                manifest["input"]["path"] == str(folder_outcome.input_path),
                "manifest input path is wrong",
            )
            _check(
                manifest["input"]["sha256"] == hashlib.sha256(deck.encode("utf-8")).hexdigest(),
                "manifest input hash does not match the exported deck",
            )
            _check(
                manifest["completion"]["status"] == "compiled",
                "exported manifest must remain uncomputed",
            )
            _check(
                sorted(path.name for path in folder_target.iterdir())
                == ["manifest.json", "model.supan"],
                "folder export wrote unexpected files",
            )
    finally:
        FreeCAD.closeDocument(document.Name)


class _Workspace:
    def __init__(self, manifest_path: Path) -> None:
        self.manifest_path = manifest_path


def _check_publication(topology: str, points: list[tuple[float, float, float]]) -> None:
    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.publish import FreeCADPublisher
    from suanpan_fem.framework.results.model import RecoveredField, RecoveredResult

    document = FreeCAD.newDocument(f"Publish_{topology}")
    try:
        analysis = ObjectsFem.makeAnalysis(document, "Analysis")
        count = len(points)
        tags = list(range(1, count + 1))
        manifest = {
            "nodes": [
                {
                    "tag": node_id,
                    "framework_id": str(node_id),
                    "host_index": node_id,
                    "coordinates": [coordinate / 1000.0 for coordinate in point],
                }
                for node_id, point in enumerate(points, start=1)
            ],
            "cells": [
                {
                    "framework_id": "1",
                    "topology": topology,
                    "connectivity": tags,
                }
            ],
        }
        directory = Path(tempfile.mkdtemp(prefix="suanpan-host-publication-"))
        manifest_path = directory / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        fields = {
            "U": RecoveredField(
                "U",
                "PointData",
                ("UX", "UY", "UZ"),
                {
                    str(node_id): (point[0] * 1.0e-4, 0.0, 0.0)
                    for node_id, point in enumerate(points, start=1)
                },
                "shared",
                "point_direct",
            ),
            "S": RecoveredField(
                "S",
                "PointData",
                ("SXX", "SYY", "SZZ", "SXY", "SXZ", "SYZ"),
                {
                    str(node_id): (210.0e6, 0.0, 0.0, 0.0, 0.0, 0.0)
                    for node_id in range(1, count + 1)
                },
                "shared",
                "point_reorder",
            ),
            "E": RecoveredField(
                "E",
                "PointData",
                ("EXX", "EYY", "EZZ", "EXY", "EXZ", "EYZ"),
                {str(node_id): (0.001, 0.0, 0.0, 0.0, 0.0, 0.0) for node_id in range(1, count + 1)},
                "shared",
                "point_reorder",
            ),
        }
        recovered = RecoveredResult(fields, count, 1, "")
        result = FreeCADPublisher(document, analysis, "").publish(
            recovered, _Workspace(manifest_path)
        )
        fem_mesh = result.Mesh.FemMesh
        _check(fem_mesh.NodeCount == count, f"{topology} result mesh has wrong node count")
        if topology in {"tria6", "quad8"}:
            _check(fem_mesh.FaceCount == 1, f"{topology} result mesh must contain one face")
            element_nodes = fem_mesh.getElementNodes(next(iter(fem_mesh.Faces)))
        else:
            _check(fem_mesh.VolumeCount == 1, f"{topology} result mesh must contain one volume")
            element_nodes = fem_mesh.getElementNodes(next(iter(fem_mesh.Volumes)))
        _check(
            len(element_nodes) == count,
            f"{topology} result element has {len(element_nodes)} nodes instead of {count}",
        )
        _check(len(result.NodeNumbers) == count, f"{topology} result lost nodal fields")
        displacement = max(abs(float(value)) for value in result.DisplacementLengths)
        _check(displacement > 0.0, f"{topology} result displacement is zero")
        stress = max(abs(float(value)) for value in result.vonMises)
        _check(math.isclose(stress, 210.0, rel_tol=1.0e-9), f"{topology} stress scaling is wrong")
        coordinates = fem_mesh.Nodes
        _check(
            max(abs(float(coordinates[node].x)) for node in coordinates) == 10.0,
            f"{topology} result mesh did not convert metres to millimetres",
        )
    finally:
        FreeCAD.closeDocument(document.Name)


def main() -> int:
    try:
        _check_solver_properties()
        _check_shell_and_quadratic_extraction()
        _check_export_input()
        _check_publication("tria6", _face_nodes("tria6"))
        _check_publication("quad8", _face_nodes("quad8"))
        _check_publication("hexa20", _hexa20_nodes())
    except BaseException:
        traceback.print_exc()
        return 1
    print("HOST-ADAPTERS-OK", flush=True)
    return 0


_status = main()
if _status:
    raise SystemExit(_status)
