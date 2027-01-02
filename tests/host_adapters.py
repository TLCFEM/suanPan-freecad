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


def _signed_tetra_volume(
    p0: tuple[float, float, float],
    p1: tuple[float, float, float],
    p2: tuple[float, float, float],
    p3: tuple[float, float, float],
) -> float:
    a = tuple(p1[index] - p0[index] for index in range(3))
    b = tuple(p2[index] - p0[index] for index in range(3))
    c = tuple(p3[index] - p0[index] for index in range(3))
    cross = (
        b[1] * c[2] - b[2] * c[1],
        b[2] * c[0] - b[0] * c[2],
        b[0] * c[1] - b[1] * c[0],
    )
    return (a[0] * cross[0] + a[1] * cross[1] + a[2] * cross[2]) / 6.0


def _hexa8_jacobian_determinant(points: list[tuple[float, float, float]]) -> float:
    signs = (
        (-1.0, -1.0, -1.0),
        (1.0, -1.0, -1.0),
        (1.0, 1.0, -1.0),
        (-1.0, 1.0, -1.0),
        (-1.0, -1.0, 1.0),
        (1.0, -1.0, 1.0),
        (1.0, 1.0, 1.0),
        (-1.0, 1.0, 1.0),
    )
    jacobian = [[0.0, 0.0, 0.0] for _ in range(3)]
    for sign, point in zip(signs, points, strict=True):
        for axis in range(3):
            derivative = 0.125 * sign[axis]
            for row in range(3):
                jacobian[row][axis] += point[row] * derivative
    return (
        jacobian[0][0] * (jacobian[1][1] * jacobian[2][2] - jacobian[1][2] * jacobian[2][1])
        - jacobian[0][1] * (jacobian[1][0] * jacobian[2][2] - jacobian[1][2] * jacobian[2][0])
        + jacobian[0][2] * (jacobian[1][0] * jacobian[2][1] - jacobian[1][1] * jacobian[2][0])
    )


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
        _check(solver.LineBehavior == "beam", "LineBehavior must default to beam")
        _check(
            solver.MembraneFormulation == "default",
            "MembraneFormulation must default to the catalog default",
        )
        _check(solver.nlgeom is False, "nlgeom must default to False")
        _check(solver.ElementParameters == {}, "ElementParameters must default to empty")
        _check(solver.StepTime == 1.0, "StepTime must default to one second")
        _check(solver.FixedStepSize is False, "FixedStepSize must default to False")
        _check(solver.InitialStepSize == 0.0, "InitialStepSize must default to the step time")
        _check(solver.MinimumStepSize == 1.0e-8, "unexpected default MinimumStepSize")
        _check(solver.MaximumStepSize == 0.0, "MaximumStepSize must default to the step time")
        _check(solver.MaxSubsteps == 1000, "unexpected default MaxSubsteps")
        _check(solver.SparseMatrix is False, "SparseMatrix must default to dense storage")
        _check(solver.SymmetricMatrix is False, "SymmetricMatrix must default to asymmetric")
        _check(
            solver.ConvergerType == "RelIncreDisp",
            "ConvergerType must default to RelIncreDisp",
        )
        _check(solver.ConvergenceTolerance == 1.0e-10, "unexpected convergence tolerance")
        _check(solver.MaxIterations == 20, "unexpected default MaxIterations")
        _check(solver.EigenModeCount == 4, "EigenModeCount must default to four modes")
        _check(solver.EigenModeType == "S", "EigenModeType must default to smallest magnitude")
        _check(solver.ConvergerPrint is True, "ConvergerPrint must default to True")
        _check(solver.Output == "U,S", "unexpected default Output request")
        _check(solver.Integrator == "newmark", "Integrator must default to Newmark")
        _check(solver.IntegratorParameters == {}, "IntegratorParameters must default to empty")

        # Settings are split into tiers so the editor follows the model workflow.
        expected_groups = {
            "AnalysisType": "Analysis",
            "ModelSpace": "Element selection",
            "LineBehavior": "Element selection",
            "MembraneFormulation": "Element selection",
            "nlgeom": "Element selection",
            "ElementParameters": "Element selection",
            "StepTime": "Step control",
            "FixedStepSize": "Step control",
            "InitialStepSize": "Step control",
            "MinimumStepSize": "Step control",
            "MaximumStepSize": "Step control",
            "MaxSubsteps": "Step control",
            "SparseMatrix": "Linear solver",
            "SymmetricMatrix": "Linear solver",
            "ConvergerType": "Convergence",
            "ConvergenceTolerance": "Convergence",
            "MaxIterations": "Convergence",
            "ConvergerPrint": "Convergence",
            "Integrator": "Dynamic",
            "IntegratorParameters": "Dynamic",
            "EigenModeCount": "Eigen",
            "EigenModeType": "Eigen",
            "Output": "Execution and output",
            "KeepResults": "Execution and output",
            "Executable": "Execution and output",
        }
        for name, group in expected_groups.items():
            _check(
                solver.getGroupOfProperty(name) == group,
                f"{name} must be grouped under {group}",
            )

        def hidden(*names: str) -> set[str]:
            return {name for name in names if "Hidden" in solver.getPropertyStatus(name)}

        procedure_only = (
            "Integrator",
            "IntegratorParameters",
            "EigenModeCount",
            "EigenModeType",
        )
        _check(
            hidden(*procedure_only) == set(procedure_only),
            "static analysis must hide dynamic and eigen settings",
        )
        _check(
            hidden("StepTime", "ConvergenceTolerance") == set(),
            "static analysis must expose step and convergence controls",
        )

        solver.AnalysisType = "dynamic"
        _check(
            hidden(*procedure_only) == {"EigenModeCount", "EigenModeType"},
            "dynamic analysis must expose integrator settings only",
        )

        solver.AnalysisType = "frequency"
        _check(
            hidden(*procedure_only)
            == {
                "Integrator",
                "IntegratorParameters",
            },
            "eigen analysis must expose eigen settings only",
        )
        step_and_convergence = (
            "StepTime",
            "FixedStepSize",
            "ConvergerType",
            "ConvergenceTolerance",
            "MaxIterations",
        )
        _check(
            hidden(*step_and_convergence) == set(step_and_convergence),
            "eigen analysis must hide the unused step and convergence controls",
        )

        solver.AnalysisType = "static"
        _check(
            hidden(*procedure_only) == set(procedure_only),
            "returning to static must hide procedure-specific settings again",
        )
        solver.ConvergerType = "FixedNumber"
        _check(
            hidden("ConvergenceTolerance") == {"ConvergenceTolerance"},
            "FixedNumber must hide the unused convergence tolerance",
        )
        solver.ConvergerType = "RelIncreDisp"
        _check(
            hidden("ConvergenceTolerance") == set(),
            "scalar convergers must expose the convergence tolerance",
        )

    finally:
        FreeCAD.closeDocument(document.Name)


def _check_analysis_configuration() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot
    from suanpan_fem.catalog.registry import CATALOG
    from suanpan_fem.framework.compiler import compile_snapshot
    from suanpan_fem.framework.units import TIME

    document, analysis = _volume_document("hexa20")
    try:
        solver = next(obj for obj in analysis.Group if obj.TypeId == "Fem::FemSolverObjectPython")
        solver.StepTime = 2.5
        solver.FixedStepSize = True
        solver.InitialStepSize = 0.5
        solver.MinimumStepSize = 1.0e-4
        solver.MaximumStepSize = 0.0
        solver.MaxSubsteps = 250
        solver.SparseMatrix = False
        solver.SymmetricMatrix = True
        solver.ConvergerType = "AbsIncreEnergy"
        solver.ConvergenceTolerance = 1.0e-8
        solver.MaxIterations = 12
        solver.ConvergerPrint = False
        solver.AnalysisType = "static"
        document.recompute()

        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check(
            not any(item.severity == "error" for item in diagnostics),
            "analysis configuration extraction raised errors",
        )
        settings = snapshot.analysis
        _check(settings.procedure == "linear_static", "analysis type was not mapped")
        _check(settings.step_time.value == 2.5, "StepTime was not extracted")
        _check(settings.step_time.dimension == TIME, "StepTime lost its time dimension")
        controls = settings.controls
        _check(controls["fixed_step_size"] is True, "FixedStepSize was not extracted")
        _check(controls["ini_step_size"].value == 0.5, "InitialStepSize was not extracted")
        _check(controls["min_step_size"].value == 1.0e-4, "MinimumStepSize was not extracted")
        _check(
            controls["max_step_size"].value == 2.5,
            "MaximumStepSize zero must follow the step time",
        )
        _check(controls["max_substep"] == 250, "MaxSubsteps was not extracted")
        _check(controls["sparse_mat"] is False, "dense storage kept sparse enabled")
        _check(controls["band_mat"] is True, "dense storage must assume banded storage")
        _check(controls["symm_mat"] is True, "symmetric storage was not selected")
        _check(
            controls["converger"]["type"] == "AbsIncreEnergy",
            "ConvergerType was not extracted",
        )
        _check(
            controls["converger"]["tolerance"] == 1.0e-8,
            "convergence tolerance was not extracted",
        )
        _check(controls["converger"]["iteration"] == 12, "MaxIterations was not extracted")
        _check(controls["converger"]["print_flag"] == 0, "ConvergerPrint was not extracted")
        compilation = compile_snapshot(snapshot, CATALOG)
        _check(
            "converger AbsIncreEnergy 1 1e-08 12 0" in compilation.deck.splitlines(),
            "selected converger type was not emitted",
        )

        solver.ConvergerType = "FixedNumber"
        solver.MaxIterations = 7
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check(
            not any(item.severity == "error" for item in diagnostics),
            "fixed-number converger extraction raised errors",
        )
        converger = snapshot.analysis.controls["converger"]
        _check(converger["type"] == "FixedNumber", "FixedNumber type was not extracted")
        _check("tolerance" not in converger, "FixedNumber must not extract a tolerance")
        _check(converger["iteration"] == 7, "FixedNumber iteration limit was not extracted")
        compilation = compile_snapshot(snapshot, CATALOG)
        _check(
            "converger FixedNumber 1 7 0" in compilation.deck.splitlines(),
            "FixedNumber command was not emitted without a tolerance",
        )
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_eigen_configuration() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot

    document, analysis = _volume_document("hexa20")
    try:
        solver = next(obj for obj in analysis.Group if obj.TypeId == "Fem::FemSolverObjectPython")
        material = next(obj for obj in analysis.Group if obj.isDerivedFrom("App::MaterialObject"))
        material.Material = {
            "Name": "Steel",
            "YoungsModulus": "210000 MPa",
            "PoissonRatio": "0.3",
            "Density": "7850 kg/m^3",
        }
        solver.AnalysisType = "frequency"
        solver.EigenModeCount = 6
        solver.EigenModeType = "L"
        solver.SparseMatrix = False
        solver.SymmetricMatrix = True
        document.recompute()

        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check(
            not any(item.severity == "error" for item in diagnostics),
            "eigen configuration extraction raised errors",
        )
        settings = snapshot.analysis
        _check(settings.procedure == "eigen", "frequency analysis type was not mapped")
        _check(
            settings.step_parameters == {"num_mode": 6, "type": "L"},
            "eigen step parameters were not extracted",
        )
        controls = settings.controls
        _check(
            set(controls) == {"sparse_mat", "band_mat", "symm_mat"},
            "eigen controls must only expose the storage switches",
        )
        _check(controls["sparse_mat"] is False, "eigen dense storage kept sparse enabled")
        _check(controls["band_mat"] is True, "eigen dense storage must use banded matrices")
        _check(controls["symm_mat"] is True, "eigen symmetric storage was not extracted")
        _check(
            settings.step_time.value == 1.0,
            "StepTime is not used but must keep its default",
        )
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_dynamic_configuration() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot
    from suanpan_fem.catalog.registry import CATALOG
    from suanpan_fem.framework.compiler import compile_snapshot

    document, analysis = _volume_document("hexa20")
    try:
        solver = next(obj for obj in analysis.Group if obj.TypeId == "Fem::FemSolverObjectPython")
        material = next(obj for obj in analysis.Group if obj.isDerivedFrom("App::MaterialObject"))
        material.Material = {
            "Name": "Steel",
            "YoungsModulus": "210000 MPa",
            "PoissonRatio": "0.3",
            "Density": "7850 kg/m^3",
        }
        solver.AnalysisType = "dynamic"
        solver.StepTime = 0.5
        document.recompute()

        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check(
            not any(item.severity == "error" for item in diagnostics),
            "dynamic configuration extraction raised errors",
        )
        settings = snapshot.analysis
        _check(settings.procedure == "dynamic", "dynamic analysis type was not mapped")
        _check(settings.integrator == "newmark", "dynamic analysis must default to Newmark")
        _check(
            settings.integrator_parameters == {},
            "empty integrator parameter map must stay empty for defaults",
        )
        _check(settings.step_time.value == 0.5, "dynamic step time was not extracted")
        compilation = compile_snapshot(snapshot, CATALOG)
        lines = compilation.deck.splitlines()
        _check("step dynamic 1 0.5" in lines, "dynamic deck lost the step command")
        _check("integrator Newmark 1" in lines, "dynamic deck lost default Newmark")
        integrator = compilation.manifest["analysis"]["integrator"]
        _check(integrator["key"] == "newmark", "dynamic manifest integrator key is wrong")
        _check(
            integrator["parameters"] == {"alpha": 0.25, "beta": 0.5},
            "dynamic manifest Newmark defaults are wrong",
        )

        solver.IntegratorParameters = {"alpha": "0.3", "beta": "0.6"}
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check(
            not any(item.severity == "error" for item in diagnostics),
            "custom Newmark extraction raised errors",
        )
        _check(
            snapshot.analysis.integrator_parameters == {"alpha": 0.3, "beta": 0.6},
            "custom Newmark parameters were not extracted",
        )
        compilation = compile_snapshot(snapshot, CATALOG)
        _check(
            "integrator Newmark 1 0.3 0.6" in compilation.deck.splitlines(),
            "custom Newmark deck parameters are wrong",
        )

        solver.Integrator = "gssss_u0"
        solver.IntegratorParameters = {"r1": "0.5", "r2": "0.6", "r3": "0.9"}
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check(
            not any(item.severity == "error" for item in diagnostics),
            "GSSSS extraction raised errors",
        )
        _check(snapshot.analysis.integrator == "gssss_u0", "GSSSS integrator was not extracted")
        _check(
            snapshot.analysis.integrator_parameters == {"r1": 0.5, "r2": 0.6, "r3": 0.9},
            "GSSSS parameters were not extracted",
        )
        compilation = compile_snapshot(snapshot, CATALOG)
        _check(
            "integrator GSSSSU0 1 0.5 0.6 0.9" in compilation.deck.splitlines(),
            "GSSSS deck parameters are wrong",
        )

        for bad_parameters in ({"r1": "inf"}, {"unknown": "1"}, {"R1": "0.5", "r1": "0.6"}):
            solver.IntegratorParameters = bad_parameters
            document.recompute()
            _, diagnostics = extract_snapshot(document, analysis)
            _check(
                "freecad.integrator.parameter" in {item.code for item in diagnostics},
                f"invalid integrator parameters accepted: {bad_parameters}",
            )

        solver.IntegratorParameters = {"r1": "not-a-number"}
        document.recompute()
        _, diagnostics = extract_snapshot(document, analysis)
        _check(
            "freecad.integrator.parameter" in {item.code for item in diagnostics},
            "non-numeric integrator parameter was accepted",
        )

        # Static and eigen analyses ignore dynamic integrator settings.
        for analysis_type, expected_procedure in (
            ("static", "linear_static"),
            ("frequency", "eigen"),
        ):
            solver.AnalysisType = analysis_type
            solver.Integrator = "gssss_v0"
            solver.IntegratorParameters = {"r1": "0.5", "r2": "0.5", "r3": "0.5"}
            document.recompute()
            snapshot, diagnostics = extract_snapshot(document, analysis)
            _check(
                not any(item.severity == "error" for item in diagnostics),
                f"{analysis_type} extraction raised errors",
            )
            _check(
                snapshot.analysis.procedure == expected_procedure,
                f"{analysis_type} procedure mapping changed",
            )
            _check(
                snapshot.analysis.integrator is None
                and snapshot.analysis.integrator_parameters == {},
                f"{analysis_type} analysis must ignore integrator settings",
            )
    finally:
        FreeCAD.closeDocument(document.Name)


def _line_document(
    *,
    behavior: str,
    model_space: str,
    section_type: str = "Rectangular",
    rotation_angle: float = 0.0,
) -> tuple[object, object]:
    import Fem
    import FreeCAD
    import ObjectsFem
    import Part
    from suanpan_fem.adapters.freecad.solver import create as create_solver

    document = FreeCAD.newDocument(f"Line_{behavior}_{model_space.replace(' ', '_')}")
    line = document.addObject("Part::Feature", "Beam")
    line.Shape = Part.makeLine(FreeCAD.Vector(0, 0, 0), FreeCAD.Vector(10, 0, 0))
    document.recompute()

    mesh = ObjectsFem.makeMeshGmsh(document, "Mesh")
    fem_mesh = Fem.FemMesh()
    fem_mesh.addNode(0.0, 0.0, 0.0, 1)
    fem_mesh.addNode(10.0, 0.0, 0.0, 2)
    fem_mesh.addEdge([1, 2], 1)
    mesh.FemMesh = fem_mesh
    mesh.Shape = line

    material = ObjectsFem.makeMaterialSolid(document, "Material")
    material.Material = {
        "Name": "Steel",
        "YoungsModulus": "210000 MPa",
        "PoissonRatio": "0.3",
    }
    material.References = []

    section = ObjectsFem.makeElementGeometry1D(document, section_type, 2.0, 3.0, name="Section")
    section.References = [(line, ("Edge1",))]

    fixed = ObjectsFem.makeConstraintFixed(document, "Fixed")
    fixed.References = [(line, ("Vertex1",))]

    analysis = ObjectsFem.makeAnalysis(document, "Analysis")
    for obj in (mesh, material, section, fixed):
        analysis.addObject(obj)

    if behavior == "beam":
        rotation = ObjectsFem.makeElementRotation1D(document, "Rotation")
        rotation.Rotation = rotation_angle
        rotation.References = [(line, ("Edge1",))]
        analysis.addObject(rotation)

    solver = create_solver(document, "SolverSuanPan")
    solver.ModelSpace = model_space
    solver.LineBehavior = behavior
    analysis.addObject(solver)
    document.recompute()
    return document, analysis


def _check_line_extraction() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot

    document, analysis = _line_document(behavior="beam", model_space="3D")
    try:
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "line extraction diagnostics")
        _check(snapshot.mesh.dimension == 2, "edge mesh must keep dimension 2")
        _check(snapshot.analysis.dimension == 3, "spatial line analysis must be 3D")
        cell = snapshot.mesh.cells[0]
        _check(cell.topology_key == "line2", "edge mesh did not map to line2")
        _check(cell.node_ids == ("1", "2"), "line element connectivity changed")
        _check(len(snapshot.sections) == 1, "beam section was not extracted")
        section = snapshot.sections[0]
        _check(section.section_key == "rectangle_3d", "spatial beam section family is wrong")
        _check(section.parameters["width"].value == 0.002, "beam width was not converted")
        _check(section.parameters["height"].value == 0.003, "beam height was not converted")
        _check(len(snapshot.orientations) == 1, "beam orientation was not extracted")
        orientation = snapshot.orientations[0]
        _check(orientation.orientation_key == "beam_3d", "orientation family is wrong")
        _check(
            tuple(round(value, 9) for value in orientation.vector) == (0.0, 0.0, 1.0),
            "beam orientation vector is wrong",
        )
        _check(
            snapshot.supports[0].active_dofs == ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ"),
            "spatial beam active DOFs are incomplete",
        )
    finally:
        FreeCAD.closeDocument(document.Name)

    document, analysis = _line_document(behavior="beam", model_space="plane stress")
    try:
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "planar beam diagnostics")
        _check(snapshot.analysis.dimension == 2, "planar beam analysis must be 2D")
        _check(snapshot.sections[0].section_key == "rectangle_2d", "planar section wrong")
        _check(not snapshot.orientations, "planar beam must not extract an orientation")
        _check(
            snapshot.supports[0].active_dofs == ("UX", "UY", "ROTZ"),
            "planar beam active DOFs are incomplete",
        )
    finally:
        FreeCAD.closeDocument(document.Name)

    document, analysis = _line_document(behavior="truss", model_space="3D")
    try:
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "truss extraction diagnostics")
        section = snapshot.sections[0]
        _check(section.section_key == "truss_area", "truss section family is wrong")
        _check(section.parameters["area"].value == 1.0e-5, "truss area was not converted")
        _check(not snapshot.orientations, "truss must not extract an orientation")
        _check(
            snapshot.supports[0].active_dofs == ("UX", "UY", "UZ"),
            "truss active DOFs are incomplete",
        )
    finally:
        FreeCAD.closeDocument(document.Name)

    document, analysis = _line_document(behavior="beam", model_space="3D", section_type="Circular")
    try:
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "circular beam diagnostics")
        section = snapshot.sections[0]
        _check(section.section_key == "circle_3d", "circular section family is wrong")
        _check(section.parameters["radius"].value == 0.0015, "circular radius was not converted")
    finally:
        FreeCAD.closeDocument(document.Name)

    document, analysis = _line_document(behavior="beam", model_space="3D", section_type="Pipe")
    try:
        _, diagnostics = extract_snapshot(document, analysis)
        _check(
            "freecad.section.type" in {item.code for item in diagnostics},
            "unsupported section type was not reported",
        )
    finally:
        FreeCAD.closeDocument(document.Name)

    document, analysis = _line_document(behavior="beam", model_space="3D")
    try:
        from suanpan_fem.adapters.freecad.hostrun import export_model_input

        with tempfile.TemporaryDirectory(prefix="suanpan-line-export-") as temporary:
            target = Path(temporary) / "line"
            outcome = export_model_input(document, analysis, target)
            _check(outcome.succeeded, "line export reported failure")
            deck = outcome.input_path.read_text(encoding="utf-8")
            _check("material Elastic1D " in deck, "line export lost the 1D material")
            _check("section Rectangle3D " in deck, "line export lost the section command")
            _check("orientation B3DL " in deck, "line export lost the orientation command")
            _check("element B31 " in deck, "line export lost the beam element")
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


def _check_membrane_formulation_selection() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot
    from suanpan_fem.catalog.registry import CATALOG
    from suanpan_fem.framework.compiler import compile_snapshot

    document, analysis = _face_document("quad4", model_space="plane stress")
    try:
        solver = next(obj for obj in analysis.Group if obj.TypeId == "Fem::FemSolverObjectPython")
        solver.MembraneFormulation = "membrane.gcmq"
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "GCMQ extraction diagnostics")
        _check(len(snapshot.formulations) == 1, "GCMQ selection was not extracted")
        assignment = snapshot.formulations[0]
        _check(
            assignment.formulation_key == "membrane.gcmq",
            "GCMQ selection has the wrong formulation key",
        )
        _check(
            snapshot.supports[0].active_dofs == ("UX", "UY", "ROTZ"),
            "GCMQ must add the drilling DOF",
        )
        compilation = compile_snapshot(snapshot, CATALOG)
        lines = compilation.deck.splitlines()
        _check(
            any(line.startswith("element GCMQ ") for line in lines),
            "GCMQ selection did not emit the full solver token",
        )
        _check(
            any(line.startswith("penaltybc ") and line.split()[2] == "E" for line in lines),
            "GCMQ fixed support lost its complete-fix marker",
        )

        solver.ElementParameters = {"membrane.gcmq.simplified": "true"}
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check(
            [item.render() for item in diagnostics] == [],
            "simplified GCMQ extraction diagnostics",
        )
        compilation = compile_snapshot(snapshot, CATALOG)
        lines = compilation.deck.splitlines()
        _check(
            any(line.startswith("element SGCMQI ") for line in lines),
            "simplified GCMQ selection did not emit SGCMQI",
        )
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_element_option_extraction() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot
    from suanpan_fem.catalog.registry import CATALOG
    from suanpan_fem.framework.compiler import compile_snapshot

    document, analysis = _face_document("quad4", model_space="plane stress")
    try:
        solver = next(obj for obj in analysis.Group if obj.TypeId == "Fem::FemSolverObjectPython")
        solver.ElementParameters = {
            "membrane.cp4.reduced_scheme": "true",
            "membrane.cp4.penalty": "2.5",
        }
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "element option diagnostics")
        _check(
            snapshot.analysis.element_parameters
            == {"membrane.cp4": {"reduced_scheme": True, "penalty": 2.5}},
            "element options were not extracted",
        )
        compilation = compile_snapshot(snapshot, CATALOG)
        lines = compilation.deck.splitlines()
        _check(
            any(
                line.startswith("element CP4 ") and line.endswith(" true false 2.5")
                for line in lines
            ),
            "CP4 element options were not lowered into the deck",
        )
        _check(
            compilation.manifest["analysis"]["element_parameters"]
            == {"membrane.cp4": {"penalty": 2.5, "reduced_scheme": True}},
            "element options missing from the manifest",
        )

        solver.ElementParameters = {
            "membrane.cp4.penalty": "not-a-number",
            "unknown.option": "1",
        }
        document.recompute()
        _snapshot, diagnostics = extract_snapshot(document, analysis)
        errors = [item for item in diagnostics if item.code == "freecad.element.parameter"]
        _check(len(errors) == 2, "invalid element option entries were not diagnosed")
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_prescribed_rotation_extraction() -> None:
    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.extract import extract_snapshot

    document, analysis = _face_document("quad4", model_space="plane stress")
    try:
        solver = next(obj for obj in analysis.Group if obj.TypeId == "Fem::FemSolverObjectPython")
        solver.MembraneFormulation = "membrane.gcmq"
        fixed = document.getObject("Fixed")
        analysis.removeObject(fixed)
        document.removeObject("Fixed")
        plane = document.getObject("Plane")
        drilling = ObjectsFem.makeConstraintDisplacement(document, "Drilling")
        drilling.References = [(plane, ("Edge1",))]
        drilling.xFree = True
        drilling.yFree = True
        drilling.zFree = True
        drilling.rotxFree = True
        drilling.rotyFree = True
        drilling.rotzFree = False
        drilling.zRotation = "0.25 deg"
        analysis.addObject(drilling)
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "rotation extraction diagnostics")
        values = [(dof.dof, dof.value) for support in snapshot.supports for dof in support.dofs]
        _check(len(values) == 1 and values[0][0] == "ROTZ", "rotation DOF was not extracted")
        _check(
            math.isclose(values[0][1], math.radians(0.25), rel_tol=1.0e-9, abs_tol=1.0e-12),
            "rotation value was not converted from degrees to radians",
        )
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_nonlinear_material_extraction() -> None:
    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.extract import extract_snapshot

    # A linked nonlinear object turns the base material into BilinearJ2.
    document, analysis = _volume_document("hexa20")
    try:
        material = document.getObject("Material")
        nonlinear = ObjectsFem.makeMaterialMechanicalNonlinear(document, material)
        nonlinear.YieldPoints = ["240 MPa, 0.0", "270 MPa, 0.025"]
        nonlinear.MaterialModelNonlinearity = "kinematic hardening"
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "bilinear extraction diagnostics")
        assignment = snapshot.materials[0]
        _check(assignment.law_key == "bilinear_j2", "linked nonlinearity did not select BilinearJ2")
        _check(
            math.isclose(assignment.parameters["young_modulus"].value, 210.0e9),
            "bilinear Young's modulus is wrong",
        )
        _check(
            math.isclose(assignment.parameters["yield_stress"].value, 240.0e6),
            "bilinear yield stress is wrong",
        )
        _check(
            math.isclose(assignment.parameters["hardening_ratio"], 1200.0 / 211200.0),
            "bilinear hardening ratio is wrong",
        )
        _check(assignment.parameters["beta"] == 0.0, "kinematic hardening must set beta to zero")
    finally:
        FreeCAD.closeDocument(document.Name)

    # BilinearJ2 defines its initial yield stress at zero plastic strain.
    document, analysis = _volume_document("hexa20")
    try:
        material = document.getObject("Material")
        nonlinear = ObjectsFem.makeMaterialMechanicalNonlinear(document, material)
        nonlinear.YieldPoints = ["240 MPa, 0.001", "270 MPa, 0.026"]
        document.recompute()
        _, diagnostics = extract_snapshot(document, analysis)
        codes = {item.code for item in diagnostics}
        _check("freecad.material.yield" in codes, "nonzero initial plastic strain was accepted")
    finally:
        FreeCAD.closeDocument(document.Name)

    hyperelastic = (
        (
            {
                "MaterialLaw": "MooneyRivlin",
                "C10": "1 MPa",
                "C01": "0.5 MPa",
                "D1": "1e-8 1/Pa",
            },
            "mooney_rivlin",
        ),
        (
            {
                "HyperelasticModel": "Yeoh",
                "C10": "1 MPa",
                "C20": "-0.2 MPa",
                "C30": "0.02 MPa",
                "D1": "1e-8 1/Pa",
                "D2": "2e-8 1/Pa",
                "D3": "3e-8 1/Pa",
            },
            "yeoh",
        ),
        (
            {"MaterialLaw": "BlatzKo", "YoungsModulus": "10 MPa", "PoissonRatio": "0.45"},
            "blatz_ko",
        ),
    )
    for parameters, law in hyperelastic:
        document, analysis = _volume_document("hexa20")
        try:
            material = document.getObject("Material")
            material.Material = {"Name": "Rubber", **parameters}
            document.recompute()
            snapshot, diagnostics = extract_snapshot(document, analysis)
            _check([item.render() for item in diagnostics] == [], f"{law} extraction diagnostics")
            _check(snapshot.materials[0].law_key == law, f"{law} was not selected")
        finally:
            FreeCAD.closeDocument(document.Name)

    # Hyperelastic constants reach the framework in solver units.
    document, analysis = _volume_document("hexa20")
    try:
        material = document.getObject("Material")
        material.Material = {
            "Name": "Rubber",
            "HyperelasticModel": "MooneyRivlin",
            "C10": "1 MPa",
            "C01": "0.5 MPa",
            "D1": "1e-8 1/Pa",
            "Density": "1000 kg/m^3",
        }
        document.recompute()
        snapshot, _ = extract_snapshot(document, analysis)
        parameters = snapshot.materials[0].parameters
        _check(math.isclose(parameters["a10"].value, 1.0e6), "Mooney-Rivlin C10 is wrong")
        _check(math.isclose(parameters["a01"].value, 5.0e5), "Mooney-Rivlin C01 is wrong")
        _check(math.isclose(parameters["bulk_modulus"].value, 2.0e8), "Mooney-Rivlin K is wrong")
        _check(math.isclose(parameters["density"].value, 1000.0), "Mooney-Rivlin density is wrong")
    finally:
        FreeCAD.closeDocument(document.Name)

    # A plane model space injects the wrapper selection for 2D hyperelastic materials.
    document, analysis = _face_document("quad4", model_space="plane stress")
    try:
        material = document.getObject("Material")
        material.Material = {
            "Name": "Rubber",
            "HyperelasticModel": "Yeoh",
            "C10": "1 MPa",
            "D1": "1e-8 1/Pa",
        }
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "2D Yeoh extraction diagnostics")
        assignment = snapshot.materials[0]
        _check(assignment.law_key == "yeoh", "2D Yeoh was not selected")
        _check(assignment.parameters["plane_type"] == 0, "2D Yeoh lost its plane type")
        _check(len(assignment.parameters["a0"]) == 1, "2D Yeoh lost its constants")
    finally:
        FreeCAD.closeDocument(document.Name)

    # An empty model marker on an elastic card must not override the elastic law.
    document, analysis = _volume_document("hexa20")
    try:
        material = document.getObject("Material")
        material.Material = {
            "Name": "Steel",
            "YoungsModulus": "210000 MPa",
            "PoissonRatio": "0.3",
            "Yeoh": "",
        }
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "empty model marker diagnostics")
        _check(snapshot.materials[0].law_key == "linear_elastic", "empty model marker changed law")
    finally:
        FreeCAD.closeDocument(document.Name)

    # CDP cards extract the concrete damaged-plasticity parameters with unit conversion.
    document, analysis = _volume_document("hexa20")
    try:
        material = document.getObject("Material")
        material.Material = {
            "Name": "Concrete",
            "MaterialLaw": "CDP",
            "YoungsModulus": "32800 MPa",
            "PoissonRatio": "0.2",
            "CrackStress": "3 MPa",
            "CrushStress": "38.4 MPa",
            "CrackEnergy": "8e-3 MPa",
            "CrushEnergy": "0.8 MPa",
            "TensionHardening": "0.5",
            "CompressionHardening": "4",
            "TensionStiffnessRatio": "0.6",
            "CompressionStiffnessRatio": "0.9",
            "Dilatancy": "0.2",
            "BiaxialRatio": "1.16",
            "StiffnessRecovery": "0.2",
            "Density": "2400 kg/m^3",
        }
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "CDP extraction diagnostics")
        assignment = snapshot.materials[0]
        _check(assignment.law_key == "cdp", "CDP law was not selected")
        parameters = assignment.parameters
        _check(math.isclose(parameters["young_modulus"].value, 32.8e9), "CDP E is wrong")
        _check(math.isclose(parameters["poissons_ratio"], 0.2), "CDP nu is wrong")
        _check(math.isclose(parameters["crack_stress"].value, 3.0e6), "CDP f_t is wrong")
        _check(math.isclose(parameters["crush_stress"].value, 38.4e6), "CDP f_c is wrong")
        _check(math.isclose(parameters["crack_energy"].value, 8000.0), "CDP g_t is wrong")
        _check(math.isclose(parameters["crush_energy"].value, 8.0e5), "CDP g_c is wrong")
        _check(math.isclose(parameters["tension_hardening"], 0.5), "CDP a_t is wrong")
        _check(math.isclose(parameters["compression_hardening"], 4.0), "CDP a_c is wrong")
        _check(math.isclose(parameters["tension_stiffness_ratio"], 0.6), "CDP ratio is wrong")
        _check(math.isclose(parameters["compression_stiffness_ratio"], 0.9), "CDP ratio is wrong")
        _check(math.isclose(parameters["dilatancy"], 0.2), "CDP dilatancy is wrong")
        _check(math.isclose(parameters["biaxial_ratio"], 1.16), "CDP biaxial ratio is wrong")
        _check(math.isclose(parameters["stiffness_recovery"], 0.2), "CDP recovery is wrong")
        _check(math.isclose(parameters["density"].value, 2400.0), "CDP density is wrong")
    finally:
        FreeCAD.closeDocument(document.Name)

    # Alias spellings select CDP and inject the plane wrapper for membranes.
    document, analysis = _face_document("quad4", model_space="plane stress")
    try:
        material = document.getObject("Material")
        material.Material = {
            "Name": "Concrete",
            "Ft": "3 MPa",
            "Fc": "38.4 MPa",
            "Gt": "8e-3 MPa",
            "Gc": "0.8 MPa",
            "YoungsModulus": "32800 MPa",
            "PoissonRatio": "0.2",
            "At": "0.5",
            "Ac": "4",
            "Dt": "0.6",
            "Dc": "0.9",
            "AlphaP": "0.2",
            "BiaxialRatio": "1.16",
            "Recovery": "0.2",
        }
        document.recompute()
        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check([item.render() for item in diagnostics] == [], "2D CDP alias diagnostics")
        assignment = snapshot.materials[0]
        _check(assignment.law_key == "cdp", "CDP aliases did not select CDP")
        _check(assignment.parameters["plane_type"] == 0, "2D CDP lost its plane type")
        _check("density" not in assignment.parameters, "CDP density should be optional")
    finally:
        FreeCAD.closeDocument(document.Name)

    # Missing CDP parameters are reported instead of silently using solver defaults.
    document, analysis = _volume_document("hexa20")
    try:
        material = document.getObject("Material")
        material.Material = {"Name": "Concrete", "MaterialLaw": "CDP", "Ft": "3 MPa"}
        document.recompute()
        _, diagnostics = extract_snapshot(document, analysis)
        codes = {item.code for item in diagnostics}
        _check("freecad.material.parameter" in codes, "incomplete CDP card was accepted")
    finally:
        FreeCAD.closeDocument(document.Name)

    # Incomplete hyperelastic cards report their missing constants instead of guessing.
    document, analysis = _volume_document("hexa20")
    try:
        material = document.getObject("Material")
        material.Material = {"Name": "Rubber", "HyperelasticModel": "Yeoh"}
        document.recompute()
        _, diagnostics = extract_snapshot(document, analysis)
        codes = {item.code for item in diagnostics}
        _check(
            "freecad.material.parameter" in codes, "missing hyperelastic constants were accepted"
        )
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_mooney_example() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot
    from suanpan_fem.catalog.registry import CATALOG
    from suanpan_fem.framework.compiler import compile_snapshot

    path = _REPO / "examples" / "mooney_rivlin_perforated_plate.FCStd"
    document = FreeCAD.openDocument(str(path))
    try:
        results = [obj for obj in document.Objects if "Result" in obj.TypeId]
        _check(not results, "Mooney-Rivlin example must remain uncomputed")
        analyses = [obj for obj in document.Objects if obj.TypeId == "Fem::FemAnalysis"]
        _check(len(analyses) == 1, "Mooney-Rivlin example must not contain a CalculiX analysis")
        _check(
            document.getObject("SolverCalculiX") is None,
            "Mooney-Rivlin example must not contain a CalculiX solver",
        )
        solver = document.getObject("SolverSuanPan")
        _check(solver is not None, "Mooney-Rivlin example has no solver")
        _check(solver.nlgeom is True, "Mooney-Rivlin example must enable nlgeom")
        _check(math.isclose(float(solver.StepTime), 1.0), "example step time must be 1 s")
        _check(solver.FixedStepSize is True, "example must use fixed steps")
        _check(
            math.isclose(float(solver.InitialStepSize), 0.01),
            "example initial step must be 0.01 s",
        )
        _check(
            math.isclose(float(solver.MaximumStepSize), 0.01),
            "example maximum step must be 0.01 s",
        )

        snapshot, diagnostics = extract_snapshot(document, document.getObject("Analysis"))
        _check(
            [item.render() for item in diagnostics] == [],
            "Mooney-Rivlin example extraction diagnostics",
        )
        _check(snapshot.mesh.dimension == 3, "Mooney-Rivlin example mesh must be 3D")
        _check(snapshot.materials[0].law_key == "mooney_rivlin", "example material law")
        coordinates = {node.key: node.coordinates for node in snapshot.mesh.nodes}
        inverted = [
            cell.key
            for cell in snapshot.mesh.cells
            if _signed_tetra_volume(*(coordinates[key] for key in cell.node_ids)) <= 0.0
        ]
        _check(
            not inverted,
            f"Mooney-Rivlin example has {len(inverted)} inverted C3D4 cells after extraction",
        )
        controls = snapshot.analysis.controls
        _check(controls["fixed_step_size"] is True, "example fixed-step control")
        _check(math.isclose(controls["ini_step_size"].value, 0.01), "example initial-size control")
        _check(math.isclose(controls["max_step_size"].value, 0.01), "example maximum-size control")
        compilation = compile_snapshot(snapshot, CATALOG)
        lines = compilation.deck.splitlines()
        _check(
            any(line.startswith("material MooneyRivlin ") for line in lines),
            "example deck lost the Mooney-Rivlin material",
        )
        _check(any(line.startswith("element C3D4 ") for line in lines), "example must use C3D4")
        deck_nodes = {
            parts[1]: tuple(float(value) for value in parts[2:5])
            for parts in (line.split() for line in lines if line.startswith("node "))
        }
        inverted_deck = [
            line
            for line in lines
            if line.startswith("element C3D4 ")
            and _signed_tetra_volume(*(deck_nodes[tag] for tag in line.split()[3:7])) <= 0.0
        ]
        _check(
            not inverted_deck,
            f"example deck has {len(inverted_deck)} inverted C3D4 elements",
        )
        _check("step static 1" in lines, "example deck lost the step time")
        _check("set fixed_step_size true" in lines, "example deck lost fixed stepping")
        _check("set ini_step_size 0.01" in lines, "example deck lost the initial step size")
        _check("set max_step_size 0.01" in lines, "example deck lost the maximum step size")
        _check("set sparse_mat false" in lines, "example deck lost the default dense storage")
        _check("set band_mat true" in lines, "example deck lost the banded storage default")
        _check("set symm_mat false" in lines, "example deck lost the default asymmetric storage")
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_cdp_example() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot
    from suanpan_fem.catalog.registry import CATALOG
    from suanpan_fem.framework.compiler import compile_snapshot

    path = _REPO / "examples" / "cdp_double_edge_notched_specimen.FCStd"
    document = FreeCAD.openDocument(str(path))
    try:
        results = [obj for obj in document.Objects if "Result" in obj.TypeId]
        _check(not results, "CDP example must remain uncomputed")
        analyses = [obj for obj in document.Objects if obj.TypeId == "Fem::FemAnalysis"]
        _check(len(analyses) == 1, "CDP example must not contain a CalculiX analysis")
        _check(
            document.getObject("SolverCalculiX") is None,
            "CDP example must not contain a CalculiX solver",
        )
        solver = document.getObject("SolverSuanPan")
        _check(solver is not None, "CDP example has no solver")
        _check(solver.AnalysisType == "static", "CDP example solver must be static")
        _check(solver.ModelSpace == "plane stress", "CDP example solver must use plane stress")
        _check(
            solver.MembraneFormulation == "membrane.gcmq",
            "CDP example solver must select GCMQ",
        )
        _check(
            dict(solver.ElementParameters).get("membrane.gcmq.simplified") == "true",
            "CDP example must enable the simplified GCMQ formulation",
        )
        _check(solver.nlgeom is False, "CDP example must keep nlgeom disabled")
        _check(
            solver.ConvergerType == "AbsIncreDisp",
            "CDP example must use the absolute incremental displacement converger",
        )
        _check(math.isclose(float(solver.StepTime), 2.0), "CDP example step time must be 2 s")
        _check(solver.FixedStepSize is True, "CDP example must use fixed steps")
        _check(
            math.isclose(float(solver.InitialStepSize), 0.002),
            "CDP example initial step must be 0.002 s",
        )
        _check(
            math.isclose(float(solver.ConvergenceTolerance), 1.0e-9),
            "CDP example convergence tolerance must be 1e-9",
        )
        _check(solver.MaxIterations == 20, "CDP example maximum iterations must be 20")
        mesh = document.getObject("Mesh")
        _check(mesh is not None, "CDP example has no mesh")
        _check(mesh.FemMesh.NodeCount == 1097, "CDP reference mesh node count")
        _check(mesh.FemMesh.FaceCount == 1024, "CDP reference mesh face count")
        _check(mesh.FemMesh.VolumeCount == 0, "CDP example mesh must be planar")
        _check(
            all(len(mesh.FemMesh.getElementNodes(fid)) == 4 for fid in mesh.FemMesh.Faces),
            "CDP example mesh must contain quadrilateral elements",
        )

        snapshot, diagnostics = extract_snapshot(document, document.getObject("Analysis"))
        _check(
            [item.render() for item in diagnostics] == [],
            "CDP example extraction diagnostics",
        )
        _check(snapshot.mesh.dimension == 2, "CDP example mesh must be 2D")
        _check(
            all(cell.topology_key == "quad4" for cell in snapshot.mesh.cells),
            "CDP example must use quad4 cells",
        )
        _check(
            len(snapshot.formulations) == 1
            and snapshot.formulations[0].formulation_key == "membrane.gcmq",
            "CDP example must select the GCMQ formulation",
        )
        _check(
            len(snapshot.materials) == 1 and snapshot.materials[0].law_key == "cdp",
            "CDP example material law must be cdp",
        )
        material = snapshot.materials[0]
        _check(material.parameters["plane_type"] == 0, "CDP example must use plane stress")
        quantified = {
            "young_modulus": 32.8e9,
            "crack_stress": 3.0e6,
            "crush_stress": 38.4e6,
            "crack_energy": 8000.0,
            "crush_energy": 8.0e5,
        }
        for key, value in quantified.items():
            _check(
                math.isclose(material.parameters[key].value, value, rel_tol=1.0e-12),
                f"CDP example parameter {key} is wrong",
            )
        dimensionless = {
            "poissons_ratio": 0.2,
            "tension_hardening": 0.5,
            "compression_hardening": 4.0,
            "tension_stiffness_ratio": 0.6,
            "compression_stiffness_ratio": 0.9,
            "dilatancy": 0.2,
            "biaxial_ratio": 1.16,
            "stiffness_recovery": 0.2,
        }
        for key, value in dimensionless.items():
            _check(
                math.isclose(material.parameters[key], value, rel_tol=1.0e-12),
                f"CDP example parameter {key} is wrong",
            )
        _check(
            len(snapshot.sections) == 1 and snapshot.sections[0].section_key == "shell_thickness",
            "CDP example thickness section is missing",
        )
        _check(
            math.isclose(snapshot.sections[0].parameters["thickness"].value, 0.05),
            "CDP example thickness must be 50 mm",
        )

        amplitudes = {
            item.id.key: [(point.time, point.value) for point in item.points]
            for item in snapshot.amplitudes
        }
        _check(
            amplitudes
            == {
                "LeftUpperHorizontal": [(0.0, 0.0), (1.0, 1.0), (2.0, 1.0)],
                "TopVertical": [(0.0, 0.0), (1.0, 0.0), (2.0, 1.0)],
            },
            "CDP example amplitude tables changed",
        )
        coordinates = {node.key: node.coordinates for node in snapshot.mesh.nodes}
        supports = {}
        for support in snapshot.supports:
            _check(
                support.kind == ("prescribed_displacement" if support.amplitude else "dirichlet"),
                "CDP supports must separate restraints from displacement control",
            )
            _check(len(support.dofs) == 1, "CDP example support must prescribe one DOF")
            dof = support.dofs[0]
            _check(
                (dof.dof, support.amplitude) not in supports,
                "CDP example has duplicate support conditions",
            )
            supports[(dof.dof, support.amplitude)] = (
                dof.value,
                [coordinates[key] for key in support.node_ids],
            )
        _check(
            set(supports)
            == {
                ("ROTZ", None),
                ("UY", None),
                ("UX", None),
                ("UX", "LeftUpperHorizontal"),
                ("UY", "TopVertical"),
            },
            "CDP example support set is wrong",
        )
        tolerance = 1.0e-9
        for points in supports.values():
            _check(len(points[1]) > 0, "CDP example support has no nodes")

        def _in_mm(point: tuple[float, float, float]) -> tuple[float, float]:
            return (point[0] * 1000.0, point[1] * 1000.0)

        def _node_sets(support_key: tuple[str, str | None]) -> tuple[float, list]:
            value, nodes = supports[support_key]
            return value, [_in_mm(node) for node in nodes]

        value, points = _node_sets(("ROTZ", None))
        _check(math.isclose(value, 0.0, abs_tol=1.0e-15), "CDP drilling rotation must be zero")
        for x, y in points:
            on_edge = (
                abs(y) < tolerance
                or abs(y - 200.0) < tolerance
                or (abs(x) < tolerance and y >= 102.0 - tolerance)
                or (abs(x - 200.0) < tolerance and y <= 98.0 + tolerance)
            )
            _check(on_edge, "CDP drilling constraint selected a node off its edge")

        value, points = _node_sets(("UY", None))
        _check(math.isclose(value, 0.0, abs_tol=1.0e-15), "CDP bottom vertical fix must be zero")
        _check(
            all(abs(y) < tolerance for _, y in points),
            "CDP bottom vertical fix selected off-bottom nodes",
        )

        value, points = _node_sets(("UX", None))
        _check(math.isclose(value, 0.0, abs_tol=1.0e-15), "CDP right horizontal fix must be zero")
        _check(
            all(abs(x - 200.0) < tolerance and y <= 98.0 + tolerance for x, y in points),
            "CDP right horizontal fix selected wrong nodes",
        )

        value, points = _node_sets(("UX", "LeftUpperHorizontal"))
        _check(
            math.isclose(value, -1.65e-5, rel_tol=1.0e-9),
            "CDP left upper horizontal displacement is wrong",
        )
        _check(
            all(abs(x) < tolerance and y >= 102.0 - tolerance for x, y in points),
            "CDP left upper displacement selected wrong nodes",
        )

        value, points = _node_sets(("UY", "TopVertical"))
        _check(math.isclose(value, 1.0e-4, rel_tol=1.0e-9), "CDP top displacement is wrong")
        _check(
            all(abs(y - 200.0) < tolerance for _, y in points),
            "CDP top displacement selected wrong nodes",
        )

        settings = snapshot.analysis
        _check(settings.procedure == "linear_static", "CDP example must be a static analysis")
        _check(settings.dimension == 2, "CDP example analysis must be 2D")
        _check(settings.nlgeom is False, "CDP example analysis must be geometrically linear")
        _check(math.isclose(settings.step_time.value, 2.0), "CDP example step period changed")
        controls = settings.controls
        _check(controls["fixed_step_size"] is True, "CDP example fixed-step control changed")
        _check(
            math.isclose(controls["ini_step_size"].value, 0.002),
            "CDP example initial-step control changed",
        )
        converger = controls["converger"]
        _check(
            converger["type"] == "AbsIncreDisp",
            "CDP example converger type changed",
        )
        _check(
            math.isclose(converger["tolerance"], 1.0e-9),
            "CDP example converger tolerance changed",
        )
        _check(converger["iteration"] == 20, "CDP example converger iteration limit changed")

        compilation = compile_snapshot(snapshot, CATALOG)
        _check(
            [item.render() for item in compilation.diagnostics] == [],
            "CDP example compilation diagnostics",
        )
        lines = compilation.deck.splitlines()
        _check(
            any(line.startswith("material CDP ") for line in lines),
            "CDP example deck lost the CDP material",
        )
        _check(
            any(line.startswith("material PlaneStress ") for line in lines),
            "CDP example deck lost the PlaneStress wrapper",
        )
        _check(
            sum(line.startswith("element SGCMQI ") for line in lines) == len(snapshot.mesh.cells),
            "CDP example deck lost its simplified GCMQ elements",
        )
        _check(
            not any(line.startswith("element CP4 ") for line in lines),
            "CDP example deck unexpectedly emitted CP4 elements",
        )
        # Digests of the manual's node_f.supan (mm, six decimals) and element_f.supan
        # (element id and four node ids), in ascending tag order.
        nodes = sorted(compilation.manifest["nodes"], key=lambda item: item["tag"])
        cells = sorted(compilation.manifest["cells"], key=lambda item: item["tag"])
        geometry = "".join(
            f"{item['tag']} {item['coordinates'][0] * 1000:.6f} "
            f"{item['coordinates'][1] * 1000:.6f}\n"
            for item in nodes
        )
        topology = "".join(
            " ".join(map(str, [item["tag"], *item["connectivity"]])) + "\n" for item in cells
        )
        _check(
            hashlib.sha256(geometry.encode()).hexdigest()
            == "8108b17fbda349f4479517e545f97f8d069e9ef269bbbda64de6465e4db27ad6",
            "CDP node coordinates differ from the reference",
        )
        _check(
            hashlib.sha256(topology.encode()).hexdigest()
            == "70ce6da356698947c99238a4334171a3f1b46f3470aa748c6e1d5ffce2a12ad1",
            "CDP connectivity differs from the reference",
        )
        restraints = [line.split() for line in lines if line.startswith("penaltybc ")]
        _check(
            {row[2]: len(row) - 3 for row in restraints} == {"6": 98, "2": 33, "1": 17}
            and len(restraints) == 3,
            "CDP penalty edge coverage",
        )
        _check(len(supports["UX", "LeftUpperHorizontal"][1]) == 17, "CDP left edge coverage")
        _check(len(supports["UY", "TopVertical"][1]) == 33, "CDP top edge coverage")
        _check(
            sum(line.startswith("displacement ") for line in lines) == 2,
            "only two imposed movements",
        )
        _check(
            not any(line.startswith("criterion ") for line in lines), "unexpected element removal"
        )
        for expected_line in (
            "step static 1 2",
            "set fixed_step_size true",
            "set ini_step_size 0.002",
            "converger AbsIncreDisp 1 1e-09 20 1",
        ):
            _check(expected_line in lines, f"CDP example deck lost {expected_line!r}")

        def _amplitude_tag(name: str) -> str:
            matches = [
                line.split()[2]
                for line in lines
                if line.startswith("amplitude Tabular ") and line.endswith(f"amplitudes/{name}.txt")
            ]
            _check(len(matches) == 1, f"CDP example deck lost amplitude {name}")
            return matches[0]

        left_tag = _amplitude_tag("LeftUpperHorizontal")
        top_tag = _amplitude_tag("TopVertical")

        def _amplitude_displacement(tag: str, dof: str) -> list[float]:
            matches = [
                line.split()
                for line in lines
                if line.startswith("displacement ")
                and line.split()[2] == tag
                and line.split()[4] == dof
            ]
            _check(len(matches) == 1, f"CDP example deck lost amplitude displacement {dof}")
            return [float(parts[3]) for parts in matches]

        _check(
            math.isclose(_amplitude_displacement(left_tag, "1")[0], -1.65e-5),
            "CDP example deck lost left upper displacement",
        )
        _check(
            math.isclose(_amplitude_displacement(top_tag, "2")[0], 1.0e-4),
            "CDP example deck lost top displacement",
        )
        auxiliary = {
            item.relative_path: item.content for item in compilation.compiled.auxiliary_files
        }
        _check(
            auxiliary.get("amplitudes/LeftUpperHorizontal.txt") == "0 0\n1 1\n2 1\n",
            "CDP example left upper amplitude file changed",
        )
        _check(
            auxiliary.get("amplitudes/TopVertical.txt") == "0 0\n1 0\n2 1\n",
            "CDP example top amplitude file changed",
        )

        # A zero-valued motion with an explicit amplitude remains displacement-controlled.
        document.TopVertical.yDisplacement = 0.0
        changed, diagnostics = extract_snapshot(document, document.Analysis)
        _check(not diagnostics, "zero-amplitude motion extraction failed")
        top = next(item for item in changed.supports if item.amplitude == "TopVertical")
        _check(
            top.kind == "prescribed_displacement" and top.dofs[0].value == 0.0,
            "an amplitude changed a tabular motion into a boundary condition",
        )
    finally:
        FreeCAD.closeDocument(document.Name)


def _same_value(left: object, right: object) -> bool:
    if isinstance(left, (list, tuple)):
        return (
            isinstance(right, (list, tuple))
            and len(left) == len(right)
            and all(_same_value(a, b) for a, b in zip(left, right, strict=True))
        )
    if isinstance(left, float) and isinstance(right, float):
        return math.isclose(left, right, rel_tol=1.0e-12, abs_tol=1.0e-12)
    try:
        return bool(left == right)
    except Exception:
        return str(left) == str(right)


def _references_signature(obj: object) -> list[tuple[str, tuple[str, ...]]]:
    references = getattr(obj, "References", None) or []
    return [(target.Name, tuple(elements)) for target, elements in references]


def _geometry_kind(obj: object) -> str:
    if hasattr(obj, "Thickness"):
        return "thickness"
    if hasattr(obj, "Rotation"):
        return "rotation"
    if hasattr(obj, "TrussArea"):
        return "section"
    return "unknown"


def _check_mesh_clone(
    source: object,
    clone: object,
    *,
    exact_connectivity: bool,
    label: str,
) -> None:
    source_mesh = source.FemMesh
    clone_mesh = clone.FemMesh
    for prop in ("NodeCount", "VolumeCount", "FaceCount", "EdgeCount"):
        _check(
            getattr(source_mesh, prop) == getattr(clone_mesh, prop),
            f"{label} CalculiX mesh changed {prop}",
        )
    source_nodes = source_mesh.Nodes
    clone_nodes = clone_mesh.Nodes
    _check(source_nodes.keys() == clone_nodes.keys(), f"{label} CalculiX mesh node ids changed")
    for nid, coordinates in source_nodes.items():
        _check(
            all(
                math.isclose(a, b, rel_tol=1.0e-12, abs_tol=1.0e-12)
                for a, b in zip(coordinates, clone_nodes[nid], strict=True)
            ),
            f"{label} CalculiX mesh changed node {nid}",
        )
    if not exact_connectivity:
        return
    if source_mesh.VolumeCount:
        elements = source_mesh.Volumes
        clone_elements = clone_mesh.Volumes
    elif source_mesh.FaceCount:
        elements = source_mesh.Faces
        clone_elements = clone_mesh.Faces
    else:
        elements = source_mesh.Edges
        clone_elements = clone_mesh.Edges
    _check(tuple(elements) == tuple(clone_elements), f"{label} CalculiX mesh element ids changed")
    for element in elements:
        _check(
            tuple(source_mesh.getElementNodes(element))
            == tuple(clone_mesh.getElementNodes(element)),
            f"{label} CalculiX mesh changed element {element}",
        )


def _check_calculix_examples() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot

    specifications = (
        ("solid_c3d8_elastic", "3D", False),
        ("bilinear_j2_open_hole_coupon", "3D", False),
        ("revolved_frame_270_elastic", "3D", False),
        ("plane_stress_plate_elastic", "plane stress", False),
        ("space_frame_beam_elastic", "3D", False),
        ("planar_truss_elastic", "plane stress", True),
    )
    for name, model_space, exclude_bending in specifications:
        coupon = name == "bilinear_j2_open_hole_coupon"
        path = _REPO / "examples" / f"{name}.FCStd"
        document = FreeCAD.openDocument(str(path))
        try:
            results = [obj for obj in document.Objects if "Result" in obj.TypeId]
            _check(not results, f"{name} example must remain uncomputed")
            analyses = [obj for obj in document.Objects if obj.TypeId == "Fem::FemAnalysis"]
            _check(len(analyses) == 2, f"{name} example must contain two analyses")
            analysis_sp = document.getObject("Analysis")
            analysis_ccx = document.getObject("Analysis_CalculiX")
            _check(
                analysis_sp is not None and analysis_ccx is not None,
                f"{name} example is missing an analysis",
            )
            solver_sp = document.getObject("SolverSuanPan")
            solver_ccx = document.getObject("SolverCalculiX")
            _check(
                solver_sp is not None and solver_ccx is not None,
                f"{name} example is missing a solver",
            )
            _check(
                solver_sp in analysis_sp.Group, f"{name} suanPan solver moved out of its analysis"
            )
            _check(
                solver_ccx in analysis_ccx.Group, f"{name} CalculiX solver is not in its analysis"
            )
            _check(solver_sp is not solver_ccx, f"{name} solvers must be distinct objects")

            _check(
                solver_ccx.AnalysisType == "static",
                f"{name} CalculiX solver must be static",
            )
            _check(
                solver_ccx.ModelSpace == model_space,
                f"{name} CalculiX model space is wrong",
            )
            _check(
                solver_ccx.ReducedIntegration is False,
                f"{name} CalculiX solver must use full integration",
            )
            _check(
                solver_ccx.ExcludeBendingStiffness is exclude_bending,
                f"{name} CalculiX bending stiffness flag is wrong",
            )
            _check(
                solver_ccx.GeometricalNonlinearity is False,
                f"{name} CalculiX solver must be geometrically linear",
            )
            _check(
                solver_ccx.MaterialNonlinearity is coupon,
                f"{name} CalculiX material nonlinearity setting is wrong",
            )

            source_members = [obj for obj in analysis_sp.Group if obj is not solver_sp]
            clone_members = [obj for obj in analysis_ccx.Group if obj is not solver_ccx]
            _check(
                len(source_members) == len(clone_members),
                f"{name} CalculiX analysis has the wrong number of members",
            )
            _check(
                not (set(source_members) & set(clone_members)),
                f"{name} CalculiX analysis shares objects with the suanPan analysis",
            )
            for source in source_members:
                if source.TypeId == "Fem::FeaturePython":
                    key = (source.TypeId, _geometry_kind(source))
                else:
                    key = (source.TypeId, None)
                matches = [
                    obj
                    for obj in clone_members
                    if (
                        obj.TypeId,
                        _geometry_kind(obj) if obj.TypeId == "Fem::FeaturePython" else None,
                    )
                    == key
                ]
                _check(
                    len(matches) == 1,
                    f"{name} CalculiX analysis did not clone exactly one {key}",
                )
                clone = matches[0]
                _check(clone is not source, f"{name} CalculiX member is not a clone")
                _check(
                    _references_signature(clone) == _references_signature(source),
                    f"{name} CalculiX member {clone.Name} changed geometry references",
                )
                if source.isDerivedFrom("App::MaterialObject"):
                    _check(
                        clone.Material == source.Material,
                        f"{name} CalculiX material changed parameters",
                    )
                    _check(
                        clone.MaterialName == source.MaterialName,
                        f"{name} CalculiX material changed name",
                    )
                    if hasattr(source, "Category"):
                        _check(
                            clone.Category == source.Category,
                            f"{name} CalculiX material changed category",
                        )
                elif source.TypeId.startswith("Fem::FemMesh"):
                    _check_mesh_clone(
                        source,
                        clone,
                        exact_connectivity=not coupon and name != "solid_c3d8_elastic",
                        label=name,
                    )
                elif source.TypeId == "Fem::ConstraintFixed":
                    _check(
                        _same_value(source.Scale, clone.Scale),
                        f"{name} CalculiX fixed support changed scale",
                    )
                elif source.TypeId == "Fem::ConstraintForce":
                    for prop in (
                        "Force",
                        "DirectionVector",
                        "Reversed",
                        "AmplitudeValues",
                        "EnableAmplitude",
                    ):
                        if hasattr(source, prop):
                            _check(
                                _same_value(getattr(source, prop), getattr(clone, prop)),
                                f"{name} CalculiX force changed {prop}",
                            )
                    source_direction = getattr(source, "Direction", None)
                    clone_direction = getattr(clone, "Direction", None)
                    if source_direction:
                        _check(
                            clone_direction is not None
                            and clone_direction[0] is source_direction[0]
                            and tuple(clone_direction[1]) == tuple(source_direction[1]),
                            f"{name} CalculiX force changed its direction reference",
                        )
                elif source.TypeId == "Fem::ConstraintDisplacement":
                    for prop in (
                        "xFree",
                        "yFree",
                        "zFree",
                        "rotxFree",
                        "rotyFree",
                        "rotzFree",
                        "xDisplacement",
                        "yDisplacement",
                        "zDisplacement",
                        "xRotation",
                        "yRotation",
                        "zRotation",
                        "AmplitudeValues",
                        "EnableAmplitude",
                    ):
                        if hasattr(source, prop):
                            _check(
                                _same_value(getattr(source, prop), getattr(clone, prop)),
                                f"{name} CalculiX displacement constraint changed {prop}",
                            )
                elif source.TypeId == "Fem::FeaturePython":
                    kind = _geometry_kind(source)
                    if kind == "thickness":
                        props = ("Thickness", "Offset")
                    elif kind == "rotation":
                        props = ("Rotation",)
                    else:
                        props = (
                            "SectionType",
                            "TrussArea",
                            "RectWidth",
                            "RectHeight",
                            "CircDiameter",
                            "PipeDiameter",
                            "PipeThickness",
                            "Axis1Length",
                            "Axis2Length",
                            "BoxWidth",
                            "BoxHeight",
                            "BoxT1",
                            "BoxT2",
                            "BoxT3",
                            "BoxT4",
                        )
                    for prop in props:
                        if hasattr(source, prop):
                            _check(
                                _same_value(getattr(source, prop), getattr(clone, prop)),
                                f"{name} CalculiX geometry changed {prop}",
                            )
                else:
                    raise RuntimeError(
                        f"unexpected analysis member {source.Name} ({source.TypeId})"
                    )

            if name == "solid_c3d8_elastic":
                original_mesh = document.getObject("Mesh").FemMesh
                clone_mesh = document.getObject("Mesh_CalculiX").FemMesh
                original_nodes = original_mesh.getElementNodes(original_mesh.Volumes[0])
                clone_nodes = clone_mesh.getElementNodes(clone_mesh.Volumes[0])
                original_coordinates = [tuple(original_mesh.Nodes[nid]) for nid in original_nodes]
                clone_coordinates = [tuple(clone_mesh.Nodes[nid]) for nid in clone_nodes]
                _check(
                    _hexa8_jacobian_determinant(original_coordinates) > 0.0,
                    "solid example original hexahedron must be positively oriented",
                )
                _check(
                    _hexa8_jacobian_determinant(clone_coordinates) < 0.0,
                    "solid example CalculiX hexahedron must be pre-oriented for FreeCAD's writer",
                )
                _check(
                    set(clone_nodes) == set(original_nodes),
                    "solid example CalculiX hexahedron changed nodes",
                )
            elif name == "plane_stress_plate_elastic":
                thickness = document.getObject("Thickness_CalculiX")
                _check(thickness is not None, "plane stress example is missing cloned thickness")
                _check(
                    math.isclose(float(thickness.Thickness), 5.0),
                    "plane stress example CalculiX thickness changed",
                )
            elif name == "space_frame_beam_elastic":
                section = document.getObject("Section_CalculiX")
                _check(section is not None, "beam example is missing cloned section")
                _check(section.SectionType == "Rectangular", "beam example section type changed")
                _check(math.isclose(float(section.RectWidth), 20.0), "beam example width changed")
                _check(math.isclose(float(section.RectHeight), 30.0), "beam example height changed")
                rotation = document.getObject("Rotation_CalculiX")
                _check(rotation is not None, "beam example is missing cloned rotation")
                _check(math.isclose(float(rotation.Rotation), 0.0), "beam example rotation changed")
            elif name == "planar_truss_elastic":
                section = document.getObject("Section_CalculiX")
                _check(section is not None, "truss example is missing cloned section")
                _check(
                    math.isclose(float(section.TrussArea), 400.0),
                    "truss example CalculiX area changed",
                )
                displacement = document.getObject("Displacement_CalculiX")
                _check(displacement is not None, "truss example is missing cloned roller support")
                _check(displacement.xFree is True, "truss roller support must leave X free")
                _check(displacement.yFree is False, "truss roller support must fix Y")
                _check(displacement.zFree is True, "truss roller support must leave Z free")

            snapshot, diagnostics = extract_snapshot(document, analysis_sp)
            _check(
                not any(item.severity == "error" for item in diagnostics),
                f"{name} example suanPan extraction raised errors",
            )
            _check(
                snapshot.analysis.procedure == "linear_static", f"{name} analysis procedure changed"
            )
            if coupon:
                _check(not diagnostics, "unexpected coupon extraction diagnostics")
                _check(not solver_sp.nlgeom and solver_sp.FixedStepSize, "coupon step settings")
                _check(not solver_ccx.AutomaticIncrementation, "coupon requires fixed increments")
                _check(
                    solver_sp.InitialStepSize == solver_ccx.TimeInitialIncrement.Value == 0.05,
                    "coupon increment changed",
                )
                _check("PEEQ" in solver_sp.Output.split(","), "missing plastic strain output")
                law = snapshot.materials[0]
                _check(law.law_key == "bilinear_j2", "coupon requires BilinearJ2")
                _check(law.parameters["beta"] == 1, "coupon requires isotropic hardening")
                _check(law.parameters["yield_stress"].value == 250e6, "coupon yield stress")
                _check(math.isclose(law.parameters["hardening_ratio"], 2 / 212), "coupon tangent")
                plastic = document.Material_CalculiX.Nonlinear
                _check(
                    plastic.MaterialModelNonlinearity == "isotropic hardening"
                    and list(plastic.YieldPoints) == ["250, 0.0", "350, 0.05"],
                    "CalculiX plastic curve changed",
                )
                _check(
                    len(snapshot.mesh.nodes) == 3424 and len(snapshot.mesh.cells) == 2304,
                    "coupon structured mesh changed",
                )
                _check(
                    [len(s.node_ids) for s in snapshot.supports] == [52, 52]
                    and math.isclose(document.MovingGrip.xDisplacement.Value, 0.14),
                    "coupon grip conditions changed",
                )
                original = document.Mesh.FemMesh
                clone = document.Mesh_CalculiX.FemMesh
                # FreeCAD permutes SMESH bricks when writing CalculiX input.
                for element in original.Volumes:
                    nodes = clone.getElementNodes(element)
                    _check(
                        tuple(nodes[i] for i in (5, 6, 7, 4, 1, 2, 3, 0))
                        == tuple(original.getElementNodes(element)),
                        f"coupon brick {element} differs between solver decks",
                    )
        finally:
            FreeCAD.closeDocument(document.Name)


def _check_eigen_example() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.extract import extract_snapshot
    from suanpan_fem.catalog.registry import CATALOG
    from suanpan_fem.framework.compiler import compile_snapshot

    path = _REPO / "examples" / "solid_cantilever_eigen.FCStd"
    document = FreeCAD.openDocument(str(path))
    try:
        results = [obj for obj in document.Objects if "Result" in obj.TypeId]
        _check(not results, "eigen example must remain uncomputed")
        analyses = [obj for obj in document.Objects if obj.TypeId == "Fem::FemAnalysis"]
        _check(len(analyses) == 2, "eigen example must contain two analyses")

        solver_sp = document.getObject("SolverSuanPan")
        _check(solver_sp is not None, "eigen example has no suanPan solver")
        _check(
            solver_sp.AnalysisType == "frequency",
            "eigen example suanPan solver must be frequency",
        )
        _check(solver_sp.EigenModeCount == 4, "eigen example suanPan mode count")
        _check(solver_sp.EigenModeType == "S", "eigen example suanPan mode type")

        solver_ccx = document.getObject("SolverCalculiX")
        _check(solver_ccx is not None, "eigen example has no CalculiX solver")
        _check(
            solver_ccx.AnalysisType == "frequency",
            "eigen example CalculiX solver must be frequency",
        )
        _check(solver_ccx.EigenmodesCount == 4, "eigen example CalculiX mode count")

        mesh_sp = document.getObject("Mesh_suanPan")
        mesh_ccx = document.getObject("Mesh_CalculiX")
        _check(
            mesh_sp is not None and mesh_ccx is not None,
            "eigen example is missing a mesh",
        )
        _check(
            mesh_sp.FemMesh.NodeCount == mesh_ccx.FemMesh.NodeCount
            and mesh_sp.FemMesh.VolumeCount == mesh_ccx.FemMesh.VolumeCount,
            "eigen example analyses must share the same mesh",
        )
        _check(mesh_sp.FemMesh.VolumeCount > 0, "eigen example mesh has no volumes")

        analysis_sp = document.getObject("Analysis_suanPan")
        _check(analysis_sp is not None, "eigen example has no suanPan analysis")
        snapshot, diagnostics = extract_snapshot(document, analysis_sp)
        _check(
            not any(item.severity == "error" for item in diagnostics),
            "eigen example extraction raised errors",
        )
        _check(snapshot.mesh.dimension == 3, "eigen example mesh must be 3D")
        _check(
            all(cell.topology_key == "tetra4" for cell in snapshot.mesh.cells),
            "eigen example must use C3D4 tetrahedra",
        )
        _check(
            any(
                assignment.parameters.get("density") is not None
                and assignment.parameters["density"].value > 0.0
                for assignment in snapshot.materials
            ),
            "eigen example material must define a positive density",
        )
        settings = snapshot.analysis
        _check(settings.procedure == "eigen", "eigen example did not extract as eigen")
        _check(
            settings.step_parameters == {"num_mode": 4, "type": "S"},
            "eigen example step parameters",
        )
        compilation = compile_snapshot(snapshot, CATALOG)
        lines = compilation.deck.splitlines()
        _check("step frequency 1 4 S" in lines, "eigen example deck lost the frequency step")
        _check(
            "recorder 1 hdf5 Modal U1 U2 U3" in lines,
            "eigen example deck lost the modal recorder",
        )
        _check("save recorder 1" in lines, "eigen example deck lost modal saving")
        modal = compilation.manifest["analysis"]["modal"]
        _check(modal is not None, "eigen example manifest lost modal metadata")
        _check(modal["relative_path"] == "R1-Modal.h5", "eigen example modal path")
        _check(modal["num_modes"] == 4, "eigen example modal mode count")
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


def _check_amplitude_dialog() -> None:
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import FreeCAD
    import ObjectsFem
    from PySide6 import QtWidgets
    from suanpan_fem.gui.amplitude import AmplitudeDialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    document = FreeCAD.newDocument("AmplitudeDialog")
    try:
        analysis = ObjectsFem.makeAnalysis(document, "Analysis")
        force = ObjectsFem.makeConstraintForce(document, "Force")
        force.AmplitudeValues = ["0, 0", "1, 1"]
        analysis.addObject(force)
        document.recompute()

        dialog = AmplitudeDialog(force)
        _check(dialog.table.rowCount() == 2, "dialog did not populate default rows")
        dialog._add_row()
        _check(dialog.table.rowCount() == 3, "dialog add-row failed")
        dialog.table.remove_selected()
        _check(dialog.table.rowCount() == 2, "dialog remove-row failed")

        with tempfile.TemporaryDirectory(prefix="suanpan-amplitude-file-") as temporary:
            source = Path(temporary) / "amplitude.txt"
            source.write_text("# time magnitude\n0 0\n0.5 0.25\n1 0.5\n", encoding="utf-8")
            original = QtWidgets.QFileDialog.getOpenFileName
            QtWidgets.QFileDialog.getOpenFileName = staticmethod(
                lambda *_args, **_kwargs: (str(source), "")
            )
            try:
                dialog._load_from_file()
            finally:
                QtWidgets.QFileDialog.getOpenFileName = original
        _check(dialog.enable.isChecked(), "loading an amplitude file did not enable it")
        _check(
            [
                (dialog.table.cell_text(row, 0), dialog.table.cell_text(row, 1))
                for row in range(dialog.table.rowCount())
            ]
            == [("0", "0"), ("0.5", "0.25"), ("1", "0.5")],
            "loading an amplitude file did not populate the table",
        )
        dialog._accept()
        _check(dialog.enabled, "dialog did not keep the enable flag")
        _check(
            dialog.amplitude_values == ("0, 0", "0.5, 0.25", "1, 0.5"),
            "dialog did not format amplitude rows",
        )
    finally:
        del app
        FreeCAD.closeDocument(document.Name)


def _check_amplitude_extraction() -> None:
    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.extract import extract_snapshot
    from suanpan_fem.adapters.freecad.hostrun import export_model_input
    from suanpan_fem.catalog.registry import CATALOG
    from suanpan_fem.framework.compiler import compile_snapshot

    document, analysis = _volume_document("hexa20")
    try:
        box = document.getObject("Box")
        force = ObjectsFem.makeConstraintForce(document, "AmplitudeForce")
        force.References = [(box, ("Face6",))]
        force.Force = "1000 N"
        force.Direction = (box, ["Edge5"])
        force.EnableAmplitude = True
        force.AmplitudeValues = ["0, 0", "0.5, 0.25", "1, 0.5"]
        analysis.addObject(force)

        displacement = ObjectsFem.makeConstraintDisplacement(document, "AmplitudeDisplacement")
        displacement.References = [(box, ("Face1",))]
        displacement.xFree = False
        displacement.xDisplacement = "0.01 mm"
        displacement.EnableAmplitude = True
        displacement.AmplitudeValues = ["0, 0", "1, 0.75"]
        analysis.addObject(displacement)
        document.recompute()

        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check(
            not any(item.severity == "error" for item in diagnostics),
            "amplitude extraction reported errors",
        )
        amplitudes = {item.id.key: item for item in snapshot.amplitudes}
        _check(
            set(amplitudes) == {"AmplitudeForce", "AmplitudeDisplacement"},
            "enabled constraint amplitudes were not extracted",
        )
        _check(
            [(point.time, point.value) for point in amplitudes["AmplitudeForce"].points]
            == [(0.0, 0.0), (0.5, 0.25), (1.0, 0.5)],
            "force amplitude rows changed during extraction",
        )
        _check(
            [(point.time, point.value) for point in amplitudes["AmplitudeDisplacement"].points]
            == [(0.0, 0.0), (1.0, 0.75)],
            "displacement amplitude rows changed during extraction",
        )
        _check(
            snapshot.loads[0].amplitude == "AmplitudeForce",
            "force amplitude was not attached to the load",
        )
        _check(
            snapshot.supports[-1].amplitude == "AmplitudeDisplacement",
            "displacement amplitude was not attached to the support",
        )

        compilation = compile_snapshot(snapshot, CATALOG)
        lines = compilation.deck.splitlines()
        _check(
            "amplitude Tabular 1 amplitudes/AmplitudeDisplacement.txt" in lines,
            "displacement amplitude command is missing",
        )
        _check(
            "amplitude Tabular 2 amplitudes/AmplitudeForce.txt" in lines,
            "force amplitude command is missing",
        )
        _check(
            any(line.startswith("displacement ") and " 1 " in line for line in lines),
            "prescribed displacement did not reference its amplitude",
        )
        _check(
            any(line.startswith("cload ") and " 2 " in line for line in lines),
            "nodal force did not reference its amplitude",
        )
        manifest = compilation.manifest["amplitudes"]
        _check(len(manifest) == 2, "manifest amplitude count is wrong")
        _check(
            {item["relative_path"] for item in manifest}
            == {
                "amplitudes/AmplitudeForce.txt",
                "amplitudes/AmplitudeDisplacement.txt",
            },
            "manifest amplitude paths are wrong",
        )

        with tempfile.TemporaryDirectory(prefix="suanpan-amplitude-") as temporary:
            root = Path(temporary)
            file_target = root / "custom.supan"
            file_outcome = export_model_input(document, analysis, file_target)
            _check(file_outcome.succeeded, "amplitude file export reported failure")
            amplitude_file = file_target.parent / "amplitudes" / "AmplitudeForce.txt"
            _check(amplitude_file.is_file(), "file export did not write the amplitude file")
            _check(
                amplitude_file.read_text(encoding="utf-8") == "0 0\n0.5 0.25\n1 0.5\n",
                "exported force amplitude file content is wrong",
            )
            folder_target = root / "exported"
            folder_outcome = export_model_input(document, analysis, folder_target)
            _check(folder_outcome.succeeded, "amplitude folder export reported failure")
            _check(
                (folder_target / "amplitudes" / "AmplitudeDisplacement.txt").is_file(),
                "folder export did not write the amplitude file",
            )
            folder_manifest = json.loads(folder_outcome.manifest_path.read_text(encoding="utf-8"))
            _check(
                len(folder_manifest["amplitudes"]) == 2,
                "exported manifest lost amplitude metadata",
            )

        force.AmplitudeValues = ["0, 0", "1 1", "2 nope"]
        document.recompute()
        _, broken_diagnostics = extract_snapshot(document, analysis)
        _check(
            "freecad.amplitude.invalid" in {item.code for item in broken_diagnostics},
            "an invalid FreeCAD amplitude table was accepted",
        )

        force.EnableAmplitude = False
        displacement.EnableAmplitude = False
        document.recompute()
        plain_snapshot, plain_diagnostics = extract_snapshot(document, analysis)
        _check(
            not any(item.severity == "error" for item in plain_diagnostics),
            "disabled amplitudes raised extraction errors",
        )
        _check(plain_snapshot.amplitudes == (), "disabled amplitudes were still extracted")
        _check(
            plain_snapshot.loads[0].amplitude is None,
            "a disabled load amplitude was still referenced",
        )
        _check(
            plain_snapshot.supports[-1].amplitude is None,
            "a disabled displacement amplitude was still referenced",
        )
        plain_deck = compile_snapshot(plain_snapshot, CATALOG).deck
        _check(
            "amplitude Tabular" not in plain_deck,
            "disabled amplitudes still emitted amplitude commands",
        )
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_generic_constraints() -> None:
    import FreeCAD
    from suanpan_fem.adapters.freecad.constraints import (
        create_constraint,
        is_generic_constraint,
    )
    from suanpan_fem.adapters.freecad.extract import extract_snapshot
    from suanpan_fem.adapters.freecad.hostrun import export_model_input
    from suanpan_fem.catalog.registry import CATALOG
    from suanpan_fem.framework.compiler import compile_snapshot
    from suanpan_fem.framework.model import ConstraintTerm

    document, analysis = _volume_document("hexa20")
    try:
        constraint = create_constraint(
            document,
            "GenericMPC",
            "mpc",
            entries=["2, U2, -1.0", "3, UY, 1.5"],
            magnitude=0.25,
        )
        _check(is_generic_constraint(constraint), "generic constraint was not recognized")
        _check(
            constraint.TypeId == "Fem::ConstraintPython",
            "generic constraint has an unexpected FreeCAD type",
        )
        constraint.EnableAmplitude = True
        constraint.AmplitudeValues = ["0, 0", "1, 0.5"]
        analysis.addObject(constraint)
        document.recompute()

        snapshot, diagnostics = extract_snapshot(document, analysis)
        _check(
            not any(item.severity == "error" for item in diagnostics),
            "generic constraint extraction reported errors: "
            + "; ".join(item.render() for item in diagnostics),
        )
        _check(len(snapshot.constraints) == 1, "generic constraint was not extracted")
        extracted = snapshot.constraints[0]
        _check(extracted.id.key == "GenericMPC", "constraint identifier was not preserved")
        _check(extracted.kind == "mpc", "constraint kind was not preserved")
        _check(extracted.amplitude == "GenericMPC", "constraint amplitude was not extracted")
        _check(
            extracted.parameters
            == {
                "magnitude": 0.25,
                "terms": (
                    ConstraintTerm("2", "UY", -1.0),
                    ConstraintTerm("3", "UY", 1.5),
                ),
            },
            "generic constraint parameters were not extracted",
        )
        _check(
            [(point.time, point.value) for point in snapshot.amplitudes[0].points]
            == [(0.0, 0.0), (1.0, 0.5)],
            "constraint amplitude rows were not extracted",
        )
        member = next(item for item in snapshot.members if item.id.key == "GenericMPC")
        _check(member.disposition == "supported", "generic constraint member was not supported")

        compilation = compile_snapshot(snapshot, CATALOG)
        lines = compilation.deck.splitlines()
        _check(
            "amplitude Tabular 1 amplitudes/GenericMPC.txt" in lines,
            "constraint amplitude command is missing",
        )
        _check(
            "mpc 1 1 0.25 2 2 -1 3 2 1.5" in lines,
            "generic constraint did not lower to the expected mpc command",
        )
        manifest = compilation.manifest["constraints"]
        _check(len(manifest) == 1, "manifest constraint count is wrong")
        _check(manifest[0]["kind"] == "mpc", "manifest constraint kind is wrong")
        _check(manifest[0]["solver_token"] == "mpc", "manifest solver token is wrong")
        _check(manifest[0]["amplitude"] == "GenericMPC", "manifest amplitude is wrong")
        _check(
            manifest[0]["parameters"]["terms"]
            == [
                {"node": "2", "dof": "UY", "weight": -1.0},
                {"node": "3", "dof": "UY", "weight": 1.5},
            ],
            "manifest constraint terms are wrong",
        )

        with tempfile.TemporaryDirectory(prefix="suanpan-constraint-") as temporary:
            target = Path(temporary) / "generic.FCStd"
            document.saveAs(str(target))
            document_name = document.Name
            FreeCAD.closeDocument(document_name)
            reopened = FreeCAD.openDocument(str(target))
            try:
                reloaded_analysis = reopened.getObject("Analysis")
                reloaded = reopened.getObject("GenericMPC")
                _check(
                    is_generic_constraint(reloaded),
                    "reloaded generic constraint lost its proxy",
                )
                _check(
                    reloaded.ConstraintType == "mpc",
                    "reloaded generic constraint lost its type",
                )
                _check(
                    list(reloaded.Entries) == ["2, U2, -1.0", "3, UY, 1.5"],
                    "reloaded generic constraint lost its entries",
                )
                _check(reloaded.Magnitude == 0.25, "reloaded generic constraint lost its magnitude")
                _check(
                    reloaded.EnableAmplitude is True
                    and list(reloaded.AmplitudeValues) == ["0, 0", "1, 0.5"],
                    "reloaded generic constraint lost its amplitude",
                )
                reopened_snapshot, reopened_diagnostics = extract_snapshot(
                    reopened, reloaded_analysis
                )
                _check(
                    not any(item.severity == "error" for item in reopened_diagnostics),
                    "reloaded generic constraint extraction reported errors",
                )
                _check(
                    len(reopened_snapshot.constraints) == 1,
                    "reloaded generic constraint was not extracted",
                )
            finally:
                FreeCAD.closeDocument(reopened.Name)
        # The document was closed for the save/reload check; rebuild for the remaining checks.
        document, analysis = _volume_document("hexa20")
        alias = document.addObject("Fem::ConstraintPython", "AliasMPC")
        from suanpan_fem.adapters.freecad.constraints import Proxy

        Proxy(alias)
        alias.ConstraintType = "mpc"
        alias.ConstraintParameters = {"Magnitude": "0.125"}
        alias.Terms = ["2, 3, -2", "4, 2, 2"]
        analysis.addObject(alias)
        document.recompute()
        alias_snapshot, alias_diagnostics = extract_snapshot(document, analysis)
        _check(
            not any(item.severity == "error" for item in alias_diagnostics),
            "alias constraint properties were not extracted",
        )
        _check(
            alias_snapshot.constraints[0].parameters["magnitude"] == 0.125,
            "ConstraintParameters alias did not supply the magnitude",
        )
        _check(
            [term.dof for term in alias_snapshot.constraints[0].parameters["terms"]]
            == ["UZ", "UY"],
            "Terms alias did not supply the constraint entries",
        )
        alias_compilation = compile_snapshot(alias_snapshot, CATALOG)
        _check(
            "mpc 1 0 0.125 2 3 -2 4 2 2" in alias_compilation.deck.splitlines(),
            "alias constraint properties lowered to the wrong command",
        )

        # Invalid entries are reported during extraction without crashing.
        alias.Entries = ["malformed row", "2, UQ, 1", "2, UY, nope", "2, UY, inf"]
        document.recompute()
        _, invalid_diagnostics = extract_snapshot(document, analysis)
        entry_errors = [
            item for item in invalid_diagnostics if item.code == "freecad.constraint.entry"
        ]
        _check(len(entry_errors) == 4, "malformed constraint entries were not all reported")

        alias.Entries = []
        alias.Terms = []
        alias.ConstraintParameters = {"Magnitude": "not-a-number"}
        document.recompute()
        _, parameter_diagnostics = extract_snapshot(document, analysis)
        _check(
            "freecad.constraint.parameter" in {item.code for item in parameter_diagnostics},
            "non-numeric generic constraint parameter was accepted",
        )

        alias.ConstraintParameters = {}
        alias.Entries = []
        alias.Terms = []
        document.recompute()
        _, empty_diagnostics = extract_snapshot(document, analysis)
        _check(
            "freecad.constraint.entries" in {item.code for item in empty_diagnostics},
            "empty generic constraint entries were accepted",
        )

        with tempfile.TemporaryDirectory(prefix="suanpan-constraint-export-") as temporary:
            folder = Path(temporary) / "exported"
            alias.ConstraintParameters = {"Magnitude": "0.125"}
            alias.Entries = ["2, 3, -2", "4, 2, 2"]
            document.recompute()
            exported = export_model_input(document, analysis, folder)
            _check(exported.succeeded, "generic constraint export reported failure")
            manifest = json.loads(exported.manifest_path.read_text(encoding="utf-8"))
            _check(
                manifest["constraints"][0]["id"] == "AliasMPC",
                "exported manifest lost generic constraint metadata",
            )
    finally:
        if document is not None and document.Name in FreeCAD.listDocuments():
            FreeCAD.closeDocument(document.Name)

    # Native FreeCAD Python constraints remain unsupported and are not generic constraints.
    document, analysis = _volume_document("hexa20")
    try:
        import ObjectsFem

        tie = ObjectsFem.makeConstraintTie(document, "Tie")
        _check(not is_generic_constraint(tie), "Fem::ConstraintTie was misclassified as generic")
        analysis.addObject(tie)
        document.recompute()
        tie_snapshot, tie_diagnostics = extract_snapshot(document, analysis)
        _check(tie_snapshot.constraints == (), "native constraint leaked into generic constraints")
        _check(
            "freecad.member.unsupported" in {item.code for item in tie_diagnostics},
            "unsupported native constraint was not reported",
        )
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_constraint_dialog() -> None:
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import FreeCAD
    from PySide6 import QtWidgets
    from suanpan_fem.adapters.freecad.constraints import create_constraint
    from suanpan_fem.gui.constraint import ConstraintDialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    document, analysis = _volume_document("hexa20")
    try:
        constraint = create_constraint(
            document,
            "DialogMPC",
            "mpc",
            entries=["2, U2, -1.0", "3, UY, 1.5"],
            magnitude=0.25,
        )
        analysis.addObject(constraint)
        document.recompute()

        dialog = ConstraintDialog(constraint)
        _check(dialog.constraint_type == "mpc", "dialog did not load the constraint type")
        _check(dialog.parameter_stack.currentIndex() == 0, "dialog selected the wrong type page")
        magnitude_editor = dialog._editors["mpc"]["magnitude"]
        terms_editor = dialog._editors["mpc"]["terms"]
        _check(magnitude_editor.text() == "0.25", "dialog did not load the magnitude")
        _check(
            terms_editor.rows() == ("2, U2, -1.0", "3, UY, 1.5"),
            "dialog did not load the constraint terms",
        )
        original_rows = terms_editor.rows()
        terms_editor.set_rows([*original_rows, "4, UX", "5, UY, 1, extra"])
        _check(
            terms_editor.rows() == (*original_rows, "4, UX, ", "5, UY, 1, extra"),
            "malformed terms must remain editable",
        )
        try:
            terms_editor.terms()
        except ValueError:
            pass
        else:
            raise AssertionError("incomplete constraint term was accepted")
        terms_editor.set_rows(original_rows)
        terms_editor._add_term()
        _check(terms_editor.rows()[-1] == ", UX, 1", "dialog add-term failed")
        terms_editor.table.remove_selected()
        _check(len(terms_editor.rows()) == 2, "dialog remove-term failed")
        magnitude_editor.setText("0.5")
        dialog._accept()
        _check(
            dialog.result() == QtWidgets.QDialog.DialogCode.Accepted,
            "valid constraint dialog was not accepted",
        )
        _check(
            dialog.parameter_values == {"magnitude": 0.5},
            "dialog did not parse the scalar parameter",
        )
        _check(
            dialog.term_rows == {"terms": ("2, U2, -1.0", "3, UY, 1.5")},
            "dialog lost the accepted term rows",
        )
        dialog.apply(constraint)
        document.recompute()
        _check(constraint.Parameters == {"magnitude": "0.5"}, "dialog did not store parameters")
        _check(
            list(constraint.Entries) == ["2, U2, -1.0", "3, UY, 1.5"],
            "dialog did not store term rows",
        )

        warnings: list[str] = []
        original = QtWidgets.QMessageBox.warning
        QtWidgets.QMessageBox.warning = staticmethod(
            lambda _parent, _title, text: warnings.append(text)
        )
        try:
            invalid = ConstraintDialog()
            invalid._accept()
        finally:
            QtWidgets.QMessageBox.warning = original
        _check(bool(warnings), "empty constraint dialog was accepted")
        _check(
            invalid.result() != QtWidgets.QDialog.DialogCode.Accepted,
            "invalid constraint dialog was accepted",
        )
    finally:
        del app
        FreeCAD.closeDocument(document.Name)


def _check_analysis_settings_dialog() -> None:
    import os

    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    import FreeCAD
    import ObjectsFem
    from PySide6 import QtCore, QtWidgets
    from suanpan_fem.adapters.freecad.solver import create as create_solver
    from suanpan_fem.gui.settings import AnalysisSettingsDialog

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    document = FreeCAD.newDocument("AnalysisSettingsDialog")
    try:
        analysis = ObjectsFem.makeAnalysis(document, "Analysis")
        solver = create_solver(document, "SolverSuanPan")
        analysis.addObject(solver)
        material = ObjectsFem.makeMaterialSolid(document, "Material")
        material.Material = {
            "Name": "Steel",
            "YoungsModulus": "210000 MPa",
            "PoissonRatio": "0.3",
            "Density": "7850 kg/m^3",
        }
        analysis.addObject(material)
        document.recompute()

        dialog = AnalysisSettingsDialog(solver)
        table = dialog.output
        _check(table.columnCount() == 3, "record fields need three columns")
        headings = []
        rows = {}
        for row in range(table.rowCount()):
            if table.columnSpan(row, 0) == 3:
                headings.append(table.item(row, 0).text())
                continue
            token = table.item(row, 1).text()
            rows[token] = row
            _check(bool(table.item(row, 2).text()), f"missing description for {token}")
            if token in {"DT", "DC", "PEEQ", "SP", "EE"}:
                table.item(row, 0).setCheckState(QtCore.Qt.CheckState.Checked)
        _check(
            headings
            == ["Motion", "Stress", "Total strain", "Elastic strain", "Plasticity", "Damage"],
            "unexpected output groups",
        )
        _check(table.isRowHidden(rows["V"]), "static procedure exposed velocity")
        _check(dialog.isModal(), "analysis settings dialog must be modal")
        element_page = dialog._tabs["element"]
        _check(
            dialog.tabs.tabText(dialog.tabs.indexOf(element_page)) == "Element selection",
            "element settings need a dedicated Element selection tab",
        )
        for widget in (
            dialog.model_space,
            dialog.line_behavior,
            dialog.membrane_formulation,
            dialog.nlgeom,
        ):
            _check(
                element_page.isAncestorOf(widget),
                "element settings must live on the Element selection tab",
            )
            _check(
                not dialog._tabs["analysis"].isAncestorOf(widget),
                "element settings must not remain on the Analysis tab",
            )
        _check(
            dialog.tabs.isTabVisible(dialog.tabs.indexOf(element_page)),
            "element selection tab must stay visible",
        )
        _check(
            element_page.isAncestorOf(dialog.element_options),
            "element options must live on the Element selection tab",
        )
        _check(
            dialog.element_options.formulation_combo.count() > 0,
            "element options must list catalog formulations",
        )
        options = dialog.element_options
        simplified = {"membrane.gcmq.simplified": "true"}
        options.set_parameters(simplified)
        scheme = options.option_editors["membrane.gcmq"]["int_scheme"]
        _check(
            scheme.currentData() is None and options.accept_values() == simplified,
            "automatic integration must follow the formulation",
        )
        scheme.set_value("G")
        explicit = {**simplified, "membrane.gcmq.int_scheme": "G"}
        _check(options.accept_values() == explicit, "explicit Gauss selection was dropped")
        options.set_parameters(explicit)
        _check(scheme.currentData() == "G", "explicit Gauss selection was lost on reload")
        options.set_parameters(solver.ElementParameters)
        dialog.element_options.select_formulation("membrane.cp4")
        cp4_editors = dialog.element_options.option_editors["membrane.cp4"]
        _check(
            set(cp4_editors) == {"reduced_scheme", "penalty"},
            "CP4 option editors are incomplete",
        )
        cp4_editors["reduced_scheme"].setChecked(True)
        cp4_editors["penalty"].setText("2.5")
        from suanpan_fem.catalog.formulations import FORMULATIONS

        for index in range(dialog.membrane_formulation.count()):
            key = str(dialog.membrane_formulation.itemData(index))
            text = dialog.membrane_formulation.itemText(index)
            _check(bool(text), f"membrane choice {key} has no label")
            if key == "default":
                continue
            definition = FORMULATIONS[key]
            _check(
                key in text and definition.solver_token in text,
                f"membrane choice {key} lost its key or token",
            )
            _check(
                bool(definition.description) and definition.description in text,
                f"membrane choice {key} lost its description",
            )
        material_page = dialog._tabs["material"]
        _check(
            dialog.tabs.tabText(dialog.tabs.indexOf(material_page)) == "Material selection",
            "material settings need a dedicated Material selection tab",
        )
        for widget in (
            dialog.material_combo,
            dialog.material_law,
            dialog.material_description,
            dialog.material_parameter_stack,
        ):
            _check(
                material_page.isAncestorOf(widget),
                "material settings must live on the Material selection tab",
            )
        _check(
            dialog.tabs.isTabVisible(dialog.tabs.indexOf(material_page)),
            "material selection tab must stay visible",
        )
        _check(
            dialog.material_combo.count() == 1
            and dialog.material_selection.selected_material() is material,
            "material dialog did not select the analysis material",
        )
        _check(
            dialog.material_law.currentData() == "linear_elastic",
            "material dialog did not load the linear-elastic law",
        )
        from suanpan_fem.catalog.materials import MATERIALS

        for index in range(dialog.material_law.count()):
            key = str(dialog.material_law.itemData(index))
            text = dialog.material_law.itemText(index)
            definition = MATERIALS[key]
            _check(
                key in text and definition.solver_token in text,
                f"material choice {key} lost its key or token",
            )
            _check(
                bool(definition.description) and definition.description in text,
                f"material choice {key} lost its description",
            )
        linear_editors = dialog._material_editors["linear_elastic"]
        _check(
            linear_editors["young_modulus"].text() == "210000",
            "material dialog did not load Young's modulus",
        )
        _check(
            linear_editors["poissons_ratio"].text() == "0.3",
            "material dialog did not load Poisson's ratio",
        )
        _check(
            linear_editors["density"].text() == "7850",
            "material dialog did not load density",
        )
        dialog.material_law.setCurrentIndex(dialog.material_law.findData("mooney_rivlin"))
        _check(
            dialog.material_parameter_stack.currentIndex()
            == dialog.material_law.findData("mooney_rivlin"),
            "material law selection did not switch the parameter page",
        )
        _check(
            set(dialog._material_editors["mooney_rivlin"])
            == {"bulk_modulus", "a10", "a01", "density"},
            "Mooney-Rivlin parameter fields are incomplete",
        )
        _check(
            "MooneyRivlin" in dialog.material_description.text()
            and "Nonlinear geometry" in dialog.material_description.text(),
            "material description lost the solver token or nlgeom hint",
        )
        dialog.material_law.setCurrentIndex(dialog.material_law.findData("yeoh"))
        _check(
            set(dialog._material_editors["yeoh"]) == {"a0", "a1", "density"},
            "Yeoh parameter fields are incomplete",
        )
        dialog.material_law.setCurrentIndex(dialog.material_law.findData("linear_elastic"))
        linear_editors["young_modulus"].setText("2e5")
        linear_editors["density"].setText("8000 kg/m^3")

        _check(
            dialog.analysis_type.currentData() == "static",
            "dialog did not load the solver analysis type",
        )
        _check(dialog.step_time.text() == "1", "dialog did not load the step time")
        _check(
            dialog.converger_type.currentData() == "RelIncreDisp",
            "dialog did not load the default converger type",
        )
        dialog.converger_type.setCurrentIndex(dialog.converger_type.findData("FixedNumber"))
        _check(
            not dialog.convergence_tolerance.isEnabled(),
            "FixedNumber must disable the tolerance field",
        )
        dialog.converger_type.setCurrentIndex(dialog.converger_type.findData("AbsDisp"))
        _check(
            dialog.convergence_tolerance.isEnabled(),
            "scalar convergers must enable the tolerance field",
        )
        _check(
            not dialog.tabs.isTabVisible(dialog.tabs.indexOf(dialog._tabs["dynamic"])),
            "static analysis exposed the dynamic tab",
        )
        dialog.analysis_type.setCurrentIndex(dialog.analysis_type.findData("dynamic"))
        _check(
            dialog.tabs.isTabVisible(dialog.tabs.indexOf(dialog._tabs["dynamic"])),
            "dynamic analysis did not expose the dynamic tab",
        )
        _check(
            not dialog.tabs.isTabVisible(dialog.tabs.indexOf(dialog._tabs["eigen"])),
            "dynamic analysis exposed the eigen tab",
        )
        dialog.analysis_type.setCurrentIndex(dialog.analysis_type.findData("frequency"))
        _check(
            dialog.tabs.isTabVisible(dialog.tabs.indexOf(dialog._tabs["eigen"])),
            "frequency analysis did not expose the eigen tab",
        )
        _check(
            not dialog.tabs.isTabVisible(dialog.tabs.indexOf(dialog._tabs["step"])),
            "frequency analysis exposed the step tab",
        )

        dialog.analysis_type.setCurrentIndex(dialog.analysis_type.findData("dynamic"))
        _check(not table.isRowHidden(rows["V"]), "dynamic procedure hid velocity")
        table.item(rows["V"], 0).setCheckState(QtCore.Qt.CheckState.Checked)
        dialog.step_time.setText("2.5")
        dialog.initial_step_size.setText("0.25")
        dialog.minimum_step_size.setText("1e-6")
        dialog.maximum_step_size.setText("0.5")
        dialog.max_substeps.setText("50")
        dialog.sparse_matrix.setChecked(True)
        dialog.symmetric_matrix.setChecked(True)
        dialog.integrator_parameters_editor.table.append_row("alpha", "0.3")
        dialog.integrator_parameters_editor.table.append_row("beta", "0.6")
        dialog._accept()
        _check(
            dialog.result() == QtWidgets.QDialog.DialogCode.Accepted,
            "valid analysis settings dialog was not accepted",
        )
        dialog.apply(solver)
        document.recompute()
        from suanpan_fem.adapters.freecad.materials import read_material_definition

        material_law, material_parameters = read_material_definition(material)
        _check(
            material_law == "linear_elastic",
            "dialog did not store the material law",
        )
        _check(
            math.isclose(material_parameters["young_modulus"].value, 200.0e9),
            "dialog did not store Young's modulus",
        )
        _check(
            math.isclose(material_parameters["density"].value, 8000.0),
            "dialog did not store density",
        )
        _check(solver.Output == "U,V,S,SP,EE,PEEQ,DT,DC", "dialog lost scalar outputs")
        _check(solver.AnalysisType == "dynamic", "dialog did not store AnalysisType")
        _check(solver.StepTime == 2.5, "dialog did not store StepTime")
        _check(solver.InitialStepSize == 0.25, "dialog did not store InitialStepSize")
        _check(solver.MinimumStepSize == 1.0e-6, "dialog did not store MinimumStepSize")
        _check(solver.MaximumStepSize == 0.5, "dialog did not store MaximumStepSize")
        _check(solver.MaxSubsteps == 50, "dialog did not store MaxSubsteps")
        _check(solver.SparseMatrix is True, "dialog did not store SparseMatrix")
        _check(solver.SymmetricMatrix is True, "dialog did not store SymmetricMatrix")
        _check(solver.ConvergerType == "AbsDisp", "dialog did not store ConvergerType")
        _check(
            dict(solver.IntegratorParameters) == {"alpha": "0.3", "beta": "0.6"},
            "dialog did not store IntegratorParameters",
        )
        _check(
            dict(solver.ElementParameters)
            == {"membrane.cp4.reduced_scheme": "true", "membrane.cp4.penalty": "2.5"},
            "dialog did not store ElementParameters",
        )

        warnings: list[str] = []
        original = QtWidgets.QMessageBox.warning
        QtWidgets.QMessageBox.warning = staticmethod(
            lambda _parent, _title, text: warnings.append(text)
        )
        try:
            invalid = AnalysisSettingsDialog(solver)
            invalid.initial_step_size.setText("-1")
            invalid._accept()
        finally:
            QtWidgets.QMessageBox.warning = original
        _check(bool(warnings), "invalid analysis settings dialog was accepted")
        _check(
            invalid.result() != QtWidgets.QDialog.DialogCode.Accepted,
            "invalid analysis settings dialog was accepted",
        )
        warnings.clear()
        original = QtWidgets.QMessageBox.warning
        QtWidgets.QMessageBox.warning = staticmethod(
            lambda _parent, _title, text: warnings.append(text)
        )
        try:
            invalid_material = AnalysisSettingsDialog(solver)
            invalid_material.material_law.setCurrentIndex(
                invalid_material.material_law.findData("mooney_rivlin")
            )
            invalid_material._accept()
        finally:
            QtWidgets.QMessageBox.warning = original
        _check(bool(warnings), "incomplete material law was accepted")
        _check(
            invalid_material.result() != QtWidgets.QDialog.DialogCode.Accepted,
            "invalid material law was accepted",
        )
    finally:
        del app
        FreeCAD.closeDocument(document.Name)


class _Workspace:
    def __init__(self, manifest_path: Path) -> None:
        self.manifest_path = manifest_path


def _check_publication(topology: str, points: list[tuple[float, float, float]]) -> None:
    from dataclasses import replace

    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.publish import FreeCADPublisher, PublicationError, _result_set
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
                    "framework_id": "cell-a",
                    "host_index": 42,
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
        for key, retained in (("S", "strain"), ("E", "stress")):
            grouped = replace(
                fields[key],
                grouping="material",
                values={},
                block_values={"1": {"a": (1.0,) * 6, "b": (2.0,) * 6}},
            )
            partial = replace(recovered, fields={**fields, key: grouped})
            payload = _result_set(partial, [("1", 1)])
            _check(set(payload) == {"disp", retained}, f"unexpected grouped {key} publication")

        for key in ("U", "S", "E"):
            incomplete = replace(fields[key], values={})
            try:
                _result_set(replace(recovered, fields={**fields, key: incomplete}), [("1", 1)])
            except PublicationError:
                pass
            else:
                raise AssertionError(f"accepted missing {key} values")
        publisher = FreeCADPublisher(document, analysis, "", keep_results=False)
        if topology == "line2":
            member = replace(
                fields["S"],
                components=("AxialForce", "MomentZ"),
                recovery="element_node",
                frame="member",
                grouping="element",
                component_units=("N", "N m"),
                values={},
                block_values={"1": {"cell-a": (126000.0, -3.0)}, "2": {"cell-a": (126000.0, 4.0)}},
            )
            beam = publisher.publish(
                replace(recovered, fields={"U": fields["U"], "S": member}),
                _Workspace(manifest_path),
            )
            _check(not beam.NodeStressXX, "section forces published as stresses")
            _check(
                beam.ElementNodes == [1, 2] and beam.ElementIds == [42] * 2,
                "member end identifiers were lost",
            )
            _check(
                beam.AxialForce == [126000.0] * 2 and beam.MomentZ == [-3.0, 4.0],
                "member result values changed",
            )
        if topology == "quad4":
            local = replace(
                fields["S"],
                frame="shell",
                grouping="element",
                recovery="element_node",
                components=("SXX", "SYY", "SZZ", "SXY", "SXZ", "SYZ"),
                component_units=("Pa",) * 6,
                block_values={str(node): {"cell-a": (node * 1e6,) * 6} for node in tags},
            )
            shell = publisher.publish(
                replace(recovered, fields={"U": fields["U"], "S": local}), _Workspace(manifest_path)
            )
            _check(not shell.NodeStressXX and shell.ElementNodes == tags, "incorrect shell frame")
            _check([node * 1e6 for node in tags] == shell.SXX, "local shell stress was altered")
        if topology == "tetra4":
            import vtk  # noqa: F401

            scalars = {
                token: RecoveredField(
                    token,
                    "PointData",
                    (token,),
                    {str(node): (node * scale,) for node in tags},
                    "shared",
                    "point_direct",
                )
                for token, scale in (("PEEQ", 0.001), ("MISES", 1e6), ("DC", 0.1))
            }
            from suanpan_fem.catalog.registry import CATALOG

            components = {
                "SP": (-2e6, 0.0, 3e6),
                "EE": (0.01, 0.02, 0.03, 0.04, 0.05, 0.06),
                "PEP": (-0.1, 0.0, 0.1),
                "V": (0.001, -0.002, 0.003),
                "A": (0.004, 0.005, -0.006),
            }
            extra = {
                key: replace(
                    fields["U"],
                    key=key,
                    components=CATALOG.output(key).components,
                    values={str(node): value for node in tags},
                )
                for key, value in components.items()
            }
            enriched = replace(recovered, fields={**fields, **scalars, **extra})
            first = publisher.publish(enriched, _Workspace(manifest_path))
            _check(list(first.Peeq) == [node * 0.001 for node in tags], "native Peeq mismatch")
            _check(list(first.MISES) == tags, "scalar stress must be in MPa")
            pipeline = document.getObject(first.Name + "_Fields")
            name = pipeline.Name
            data = pipeline.Data.GetPointData()
            for key, expected_value in (
                ("SP1", -2.0),
                ("SP3", 3.0),
                ("EEXZ", 0.05),
                ("EEYZ", 0.06),
                ("PEP1", -0.1),
            ):
                _check(getattr(first, key)[0] == expected_value, f"invalid {key} property")
                _check(data.GetArray(key).GetTuple1(0) == expected_value, f"invalid {key} scalar")
            for key, vector in (("V", (1.0, -2.0, 3.0)), ("A", (4.0, 5.0, -6.0))):
                _check(data.GetArray(key).GetTuple3(0) == vector, f"invalid {key} vector")
            for token in scalars:
                array = pipeline.Data.GetPointData().GetArray(token)
                prop = "Peeq" if token == "PEEQ" else token
                _check(array.GetNumberOfComponents() == 1, f"{token} must be scalar")
                for node, value in zip(first.NodeNumbers, getattr(first, prop), strict=True):
                    _check(math.isclose(array.GetValue(node - 1), value), f"misaligned {token}")
        result = publisher.publish(recovered, _Workspace(manifest_path))
        if topology == "tetra4":
            _check(document.getObject(name) is None, "old scalar pipeline was retained")
        fem_mesh = result.Mesh.FemMesh
        _check(fem_mesh.NodeCount == count, f"{topology} result mesh has wrong node count")
        if topology in {"tria6", "quad4", "quad8"}:
            _check(fem_mesh.FaceCount == 1, f"{topology} result mesh must contain one face")
            element_nodes = fem_mesh.getElementNodes(next(iter(fem_mesh.Faces)))
        elif topology == "line2":
            _check(fem_mesh.EdgeCount == 1, f"{topology} result mesh must contain one edge")
            element_nodes = fem_mesh.getElementNodes(next(iter(fem_mesh.Edges)))
        else:
            _check(fem_mesh.VolumeCount == 1, f"{topology} result mesh must contain one volume")
            element_nodes = fem_mesh.getElementNodes(next(iter(fem_mesh.Volumes)))
        _check(
            len(element_nodes) == count,
            f"{topology} result element has {len(element_nodes)} nodes instead of {count}",
        )
        expected = (1, 3, 2, 4) if topology == "tetra4" else tuple(tags)
        _check(tuple(fem_mesh.getElementNodes(42)) == expected, f"{topology} host connectivity")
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


def _check_modal_publication() -> None:
    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.publish import FreeCADPublisher
    from suanpan_fem.framework.results.model import ModalMode, ModalResult

    document = FreeCAD.newDocument("PublishModal")
    try:
        analysis = ObjectsFem.makeAnalysis(document, "Analysis")
        coordinates = [
            (0.0, 0.0, 0.0),
            (1.0, 0.0, 0.0),
            (1.0, 1.0, 0.0),
            (0.0, 1.0, 0.0),
            (0.0, 0.0, 1.0),
            (1.0, 0.0, 1.0),
            (1.0, 1.0, 1.0),
            (0.0, 1.0, 1.0),
        ]
        manifest = {
            "nodes": [
                {
                    "tag": index,
                    "framework_id": str(index),
                    "host_index": index,
                    "coordinates": list(point),
                }
                for index, point in enumerate(coordinates, start=1)
            ],
            "cells": [
                {
                    "framework_id": "1",
                    "topology": "hexa8",
                    "connectivity": list(range(1, 9)),
                }
            ],
        }
        directory = Path(tempfile.mkdtemp(prefix="suanpan-host-modal-"))
        manifest_path = directory / "manifest.json"
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")

        modes = tuple(
            ModalMode(
                number=number,
                eigenvalue=(2.0 * math.pi * frequency) ** 2,
                frequency=frequency,
                displacement={
                    str(index): (0.001 * number, 0.0, -0.001 * number) for index in range(1, 9)
                },
            )
            for number, frequency in ((1, 652.6957), (2, 1021.0294))
        )
        modal = ModalResult(modes, 8, 1, "", 2, "S")
        results = FreeCADPublisher(document, analysis, "").publish_modal(
            modal, _Workspace(manifest_path)
        )
        _check(len(results) == 2, "modal publication must create one result per mode")
        for number, result in enumerate(results, start=1):
            _check(result.Eigenmode == number, "modal result has the wrong eigenmode number")
            expected = (652.6957, 1021.0294)[number - 1]
            _check(
                math.isclose(result.EigenmodeFrequency, expected, rel_tol=1.0e-6),
                "modal result has the wrong eigenmode frequency",
            )
            _check(len(result.NodeNumbers) == 8, "modal result lost nodal values")
            _check(
                max(abs(float(value)) for value in result.DisplacementLengths) > 0.0,
                "modal result displacement is zero",
            )
    finally:
        FreeCAD.closeDocument(document.Name)


def _check_status_panel() -> None:
    import FreeCAD
    from PySide6 import QtWidgets
    from suanpan_fem.framework.diagnostics import Diagnostic, Severity
    from suanpan_fem.framework.identity import OriginRef
    from suanpan_fem.gui.status_panel import StatusPanel

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    panel = StatusPanel()
    document = FreeCAD.newDocument("EmptyAnalysis")
    try:
        panel._log_button.setEnabled(True)
        _check(not panel.start(document, None), "invalid analysis started")
        _check(panel._state_label.text() == "Failed", "failed start still shows Preparing")
        _check(not panel._log_button.isEnabled(), "stale log action after failed start")
        issues = [
            Diagnostic(Severity.ERROR, "load", "missing force", OriginRef("doc", i, str(i), "F"))
            for i in (1, 2)
        ]
        before = panel._diagnostics.count()
        panel.report(issues + issues)
        _check(panel._diagnostics.count() == before + 2, "diagnostic origins lost")
    finally:
        panel.close()
        FreeCAD.closeDocument(document.Name)
        app.processEvents()


def _check_command_icons() -> None:
    from suanpan_fem.gui import commands

    _check(
        set(commands.COMMANDS) == set(commands.ICONS),
        "command list and icon table disagree",
    )
    paths = [commands.ICONS[name] for name in commands.COMMANDS]
    _check(len(set(paths)) == len(paths), "commands must not share an icon")
    for name in commands.COMMANDS:
        path = Path(commands.ICONS[name])
        _check(path.is_file(), f"missing icon for {name}: {path}")
        _check(path.suffix.lower() == ".svg", f"unexpected icon format for {name}")

    command_types = {
        "SuanPan_CreateSolver": commands.CreateSolverCommand,
        "SuanPan_AnalysisSettings": commands.EditAnalysisSettingsCommand,
        "SuanPan_Run": commands.RunCommand,
        "SuanPan_DefineConstraint": commands.DefineConstraintCommand,
        "SuanPan_EditAmplitude": commands.EditAmplitudeCommand,
        "SuanPan_ExportInput": commands.ExportInputCommand,
        "SuanPan_ImportResults": commands.ImportResultsCommand,
        "SuanPan_Cancel": commands.CancelCommand,
        "SuanPan_Status": commands.StatusCommand,
        "SuanPan_CheckInstallation": commands.CheckInstallationCommand,
    }
    for name, command_type in command_types.items():
        resources = command_type().GetResources()
        _check(resources.get("Pixmap") == commands.ICONS[name], f"{name} has the wrong icon")
        _check(bool(resources.get("MenuText")), f"{name} lost its menu text")
        _check(bool(resources.get("ToolTip")), f"{name} lost its tooltip")


def _check_unresolved_loads() -> None:
    from types import SimpleNamespace

    import FreeCAD
    from suanpan_fem.adapters.freecad.conditions import extract_loads
    from suanpan_fem.framework.model import MeshSnapshot

    mesh = MeshSnapshot("empty", 3, (), ())
    force = SimpleNamespace(DirectionVector=FreeCAD.Vector(1, 0, 0))
    pressure = SimpleNamespace(Pressure=FreeCAD.Units.Quantity("1 MPa"), References=[])
    member = SimpleNamespace(
        cons_force=[
            {"Object": force, "NodeLoadTable": [("face", {42: 1.0})]},
            {"Object": SimpleNamespace(DirectionVector=FreeCAD.Vector())},
        ],
        cons_pressure=[{"Object": pressure}],
    )
    loads, _, diagnostics = extract_loads(member, mesh, None, "test")
    _check(not loads, "unresolved load contributed to the model")
    codes = {item.code for item in diagnostics}
    _check(
        {"freecad.force.node", "freecad.force.direction", "freecad.pressure.empty"} <= codes,
        f"unresolved loads were silently dropped: {codes}",
    )


def main() -> int:
    try:
        _check_status_panel()
        _check_command_icons()
        _check_unresolved_loads()
        _check_solver_properties()
        _check_analysis_configuration()
        _check_eigen_configuration()
        _check_dynamic_configuration()
        _check_shell_and_quadratic_extraction()
        _check_membrane_formulation_selection()
        _check_element_option_extraction()
        _check_prescribed_rotation_extraction()
        _check_nonlinear_material_extraction()
        _check_line_extraction()
        _check_mooney_example()
        _check_cdp_example()
        _check_calculix_examples()
        _check_eigen_example()
        _check_export_input()
        _check_amplitude_dialog()
        _check_amplitude_extraction()
        _check_generic_constraints()
        _check_constraint_dialog()
        _check_analysis_settings_dialog()
        _check_publication(
            "tetra4", [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0), (0.0, 10.0, 0.0), (0.0, 0.0, 10.0)]
        )
        _check_publication("tria6", _face_nodes("tria6"))
        _check_publication("quad4", _face_nodes("quad4"))
        _check_publication("quad8", _face_nodes("quad8"))
        _check_publication("hexa20", _hexa20_nodes())
        _check_publication("line2", [(0.0, 0.0, 0.0), (10.0, 0.0, 0.0)])
        _check_modal_publication()
    except BaseException:
        traceback.print_exc()
        return 1
    print("HOST-ADAPTERS-OK", flush=True)
    return 0


_status = main()
if _status:
    raise SystemExit(_status)
