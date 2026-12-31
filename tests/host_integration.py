"""Headless FreeCAD/suanPan host integration checks.

Run this script with ``freecadcmd``::

    PYTHONPATH=/path/to/repo freecadcmd tests/host_integration.py /tmp/host-run

It builds a small linear tetrahedral analysis, extracts it, runs suanPan, publishes a
native result object, saves the document, and reloads it to verify that the result
properties survive. The script prints ``HOST-OK`` and exits with code 0 on success.
"""

from __future__ import annotations

import math
import sys
import traceback
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


def _build_document(executable: str) -> tuple[object, object]:
    import FreeCAD
    import ObjectsFem
    from femexamples.meshes import generate_mesh
    from suanpan_fem.adapters.freecad.solver import create as create_solver

    document = FreeCAD.newDocument("HostIntegration")
    box = document.addObject("Part::Box", "Box")
    box.Length = 10.0
    box.Width = 10.0
    box.Height = 10.0
    document.recompute()

    analysis = ObjectsFem.makeAnalysis(document, "Analysis")
    material = ObjectsFem.makeMaterialSolid(document, "Material")
    material.Material = {
        "Name": "Steel",
        "YoungsModulus": "210000 MPa",
        "PoissonRatio": "0.3",
        "Density": "7900 kg/m^3",
    }
    material.References = []
    analysis.addObject(material)

    mesh = ObjectsFem.makeMeshGmsh(document, "Mesh")
    mesh.Shape = box
    mesh.ElementOrder = "1st"
    mesh.CharacteristicLengthMax = "6.0 mm"
    analysis.addObject(mesh)
    if not generate_mesh.mesh_from_mesher(mesh, "gmsh"):
        raise RuntimeError("gmsh meshing failed")

    fixed = ObjectsFem.makeConstraintFixed(document, "Fixed")
    fixed.References = [(box, ("Face1",))]
    analysis.addObject(fixed)

    force = ObjectsFem.makeConstraintForce(document, "Force")
    force.References = [(box, ("Face6",))]
    force.Force = "1000.0 N"
    force.Direction = (box, ["Edge5"])
    force.Reversed = True
    analysis.addObject(force)

    solver = create_solver(document)
    solver.Executable = executable
    analysis.addObject(solver)
    document.recompute()
    return document, analysis


def _result_objects(document: object) -> list[object]:
    return [
        obj
        for obj in document.Objects
        if obj.TypeId == "Fem::FemResultObjectPython" and hasattr(obj, "DisplacementVectors")
    ]


def _magnitude(values: object) -> float:
    return max((abs(float(value)) for value in values or ()), default=0.0)


def _check_unsupported_member(
    document: object, analysis: object, executable: str, out: Path
) -> None:
    """An unsupported analysis member must stop extraction before any run starts."""
    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.hostrun import start_run
    from suanpan_fem.framework.diagnostics import DiagnosticError

    box = FreeCAD.ActiveDocument.getObject("Box") or document.getObject("Box")
    bearing = ObjectsFem.makeConstraintBearing(document, "Bearing")
    bearing.References = [(box, ("Face1",))]
    analysis.addObject(bearing)
    document.recompute()
    try:
        start_run(
            document, analysis, executable=executable or None, parent_directory=out / "reject"
        )
    except DiagnosticError as error:
        codes = {item.code for item in error.diagnostics}
        if "freecad.member.unsupported" not in codes:
            raise RuntimeError(f"unexpected extraction diagnostics: {sorted(codes)}") from error
    else:
        raise RuntimeError("an unsupported analysis member did not stop the run")
    finally:
        analysis.removeObject(bearing)
        document.removeObject("Bearing")
        document.recompute()


def _check_failed_publication_is_atomic(document: object, host_run: object) -> None:
    """A publication failure must not leave partial result objects behind."""
    from suanpan_fem.adapters.freecad.publish import PublicationError
    from suanpan_fem.framework.results.model import RecoveredResult

    before = {obj.Name for obj in document.Objects}
    publisher = host_run.session.service.publisher
    if publisher is None:
        raise RuntimeError("the run did not install a publisher")
    bad = RecoveredResult(
        fields={},
        node_count=len(host_run.compilation.manifest.get("nodes", ())),
        cell_count=len(host_run.compilation.manifest.get("cells", ())),
        fingerprint=host_run.compilation.fingerprint,
    )
    try:
        publisher.publish(bad, host_run.session.prepared.workspace)
    except PublicationError:
        pass
    else:
        raise RuntimeError("an incomplete result was published")
    after = {obj.Name for obj in document.Objects}
    if after != before:
        raise RuntimeError(f"failed publication left objects behind: {sorted(after - before)}")


def _check_changed_mesh(document: object, host_run: object, recovered: object) -> None:
    """A valid result cannot be published again after an edit to the source mesh."""
    import Fem
    from suanpan_fem.adapters.freecad.publish import PublicationError

    original = document.Mesh.FemMesh
    changed = Fem.FemMesh()
    for node, point in original.Nodes.items():
        changed.addNode(point.x + (0.001 if node == 1 else 0.0), point.y, point.z, node)
    for cell in original.Volumes:
        changed.addVolume(list(original.getElementNodes(cell)), cell)
    before = {obj.Name for obj in document.Objects}
    document.Mesh.FemMesh = changed
    try:
        publisher = host_run.session.service.publisher
        publisher.publish(recovered, host_run.session.prepared.workspace)
    except PublicationError as error:
        if "changed during the solve" not in str(error):
            raise
    else:
        raise AssertionError("published a stale result")
    finally:
        document.Mesh.FemMesh = original
    if before != {obj.Name for obj in document.Objects}:
        raise AssertionError("stale publication changed the document")


def _check_detached_import(host_run: object, out: Path) -> None:
    """A finished run can be imported into another document without its source mesh."""
    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.hostrun import import_run_directory

    directory = host_run.session.prepared.workspace.directory
    detached = FreeCAD.newDocument("DetachedImport")
    try:
        analysis = ObjectsFem.makeAnalysis(detached, "DetachedAnalysis")
        outcome = import_run_directory(detached, analysis, directory)
        errors = [item.render() for item in outcome.diagnostics if item.severity.value == "error"]
        if not outcome.succeeded:
            raise RuntimeError("detached import failed:\n" + "\n".join(errors))
        result = outcome.published
        if result is None:
            raise RuntimeError("detached import published no result object")
        expected = len(host_run.compilation.manifest.get("nodes", ()))
        if len(result.NodeNumbers) != expected:
            raise RuntimeError("the detached result mesh does not match the run manifest")
        if _magnitude(result.DisplacementLengths) <= 0.0:
            raise RuntimeError("the detached result displacement is all zero")
    finally:
        FreeCAD.closeDocument(detached.Name)


def _check_eigen_run(document: object, analysis: object, executable: str, out: Path) -> None:
    """A frequency analysis must publish one native result object per eigenmode."""
    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.hostrun import (
        import_run_directory,
        run_blocking,
        solver_object,
    )

    solver = solver_object(analysis)
    if solver is None:
        raise RuntimeError("the analysis has no solver to configure for an eigen run")
    solver.AnalysisType = "frequency"
    solver.EigenModeCount = 3
    solver.EigenModeType = "S"
    solver.SparseMatrix = False
    document.recompute()

    host_run, outcome = run_blocking(
        document,
        analysis,
        executable=executable or None,
        parent_directory=out / "runs",
        run_id="eigen",
    )
    errors = [item.render() for item in outcome.diagnostics if item.severity.value == "error"]
    if not outcome.succeeded:
        raise RuntimeError("eigen run failed:\n" + "\n".join(errors))
    if outcome.modal is None:
        raise RuntimeError("an eigen run produced no modal result")
    if len(outcome.modal.modes) != 3:
        raise RuntimeError(f"unexpected eigenmode count: {len(outcome.modal.modes)}")

    published = outcome.published
    if not isinstance(published, tuple) or len(published) != 3:
        raise RuntimeError("eigen publication did not create one object per mode")
    frequencies = sorted(
        mode.frequency for mode in outcome.modal.modes if mode.frequency is not None
    )
    if len(frequencies) != 3 or frequencies[0] <= 0.0:
        raise RuntimeError(f"unexpected modal frequencies: {frequencies}")
    for number, result in enumerate(published, start=1):
        if int(result.Eigenmode) != number:
            raise RuntimeError(f"result {result.Name} has the wrong eigenmode number")
        frequency = abs(float(result.EigenmodeFrequency))
        if not math.isclose(frequency, frequencies[number - 1], rel_tol=1.0e-6):
            raise RuntimeError(
                f"result {result.Name} has frequency {frequency} not {frequencies[number - 1]}"
            )
        if _magnitude(result.DisplacementLengths) <= 0.0:
            raise RuntimeError(f"result {result.Name} has an all-zero mode shape")

    remaining = _result_objects(document)
    if {obj.Name for obj in remaining} != {obj.Name for obj in published}:
        raise RuntimeError("KeepResults=False did not replace the earlier static result")

    detached = FreeCAD.newDocument("DetachedEigen")
    try:
        detached_analysis = ObjectsFem.makeAnalysis(detached, "DetachedAnalysis")
        imported = import_run_directory(
            detached,
            detached_analysis,
            host_run.session.prepared.workspace.directory,
        )
        imported_errors = [
            item.render() for item in imported.diagnostics if item.severity.value == "error"
        ]
        if not imported.succeeded:
            raise RuntimeError("detached eigen import failed:\n" + "\n".join(imported_errors))
        if imported.modal is None or len(imported.modal.modes) != 3:
            raise RuntimeError("detached eigen import recovered no modes")
        imported_objects = imported.published
        if not isinstance(imported_objects, tuple) or len(imported_objects) != 3:
            raise RuntimeError("detached eigen import published the wrong object count")
        for result in imported_objects:
            if int(result.Eigenmode) <= 0:
                raise RuntimeError("detached eigen import lost the mode number")
            if _magnitude(result.DisplacementLengths) <= 0.0:
                raise RuntimeError("detached eigen import lost the mode shape")
    finally:
        FreeCAD.closeDocument(detached.Name)
    return [result.Name for result in published]


def check(out: Path) -> None:
    import FreeCAD
    import ObjectsFem
    from suanpan_fem.adapters.freecad.hostrun import run_blocking, solver_object

    executable = sys.argv[3] if len(sys.argv) > 3 else ""
    document, analysis = _build_document(executable)
    solver = solver_object(analysis)
    if solver is not None:
        solver.KeepResults = False
    earlier_mesh = ObjectsFem.makeMeshResult(document, "suanPan_results_Mesh")
    earlier = ObjectsFem.makeResultMechanical(document, "suanPan_results")
    earlier.Mesh = earlier_mesh
    analysis.addObject(earlier)
    document.recompute()
    host_run, outcome = run_blocking(
        document,
        analysis,
        executable=executable or None,
        parent_directory=out / "runs",
        run_id="host",
    )

    errors = [item.render() for item in outcome.diagnostics if item.severity.value == "error"]
    if not outcome.succeeded:
        raise RuntimeError("run failed:\n" + "\n".join(errors))
    if outcome.recovered is None:
        raise RuntimeError("no recovered result was produced")
    field_keys = sorted(outcome.recovered.fields)
    if "U" not in field_keys or "S" not in field_keys:
        raise RuntimeError(f"unexpected recovered fields: {field_keys}")

    published = outcome.published
    if published is None:
        raise RuntimeError("no result object was published")
    result_name = published.Name
    if _magnitude(published.DisplacementLengths) <= 0.0:
        raise RuntimeError("published displacement is all zero")
    if _magnitude(published.vonMises) <= 0.0:
        raise RuntimeError("published von Mises stress is all zero")
    if (
        document.getObject("suanPan_results") is not None
        or document.getObject("suanPan_results_Mesh") is not None
    ):
        raise RuntimeError("KeepResults=False did not remove the earlier suanPan result")

    _check_failed_publication_is_atomic(document, host_run)
    _check_changed_mesh(document, host_run, outcome.recovered)
    _check_unsupported_member(document, analysis, executable, out)
    _check_detached_import(host_run, out)
    eigen_names = _check_eigen_run(document, analysis, executable, out)

    path = out / "host_model.FCStd"
    document.saveAs(str(path))
    FreeCAD.closeDocument(document.Name)
    reloaded = FreeCAD.openDocument(str(path))
    results = _result_objects(reloaded)
    if not results:
        raise RuntimeError("the result object did not survive a save/reload cycle")
    result = next(
        (
            obj
            for obj in results
            if obj.Name == result_name and int(getattr(obj, "Eigenmode", 0)) == 0
        ),
        results[0],
    )
    if not result.NodeNumbers or not result.DisplacementVectors:
        raise RuntimeError("the reloaded result object lost its data")
    if result.Mesh.FemMesh.NodeCount != len(result.NodeNumbers):
        raise RuntimeError("the reloaded result mesh does not match its node values")
    if _magnitude(result.DisplacementLengths) <= 0.0:
        raise RuntimeError("the reloaded displacement is all zero")

    reloaded_modes = {obj.Name: obj for obj in results if int(getattr(obj, "Eigenmode", 0)) > 0}
    for name in eigen_names:
        mode = reloaded_modes.get(name)
        if mode is None:
            raise RuntimeError(f"the reloaded document lost eigenmode result {name}")
        if abs(float(mode.EigenmodeFrequency)) <= 0.0:
            raise RuntimeError(f"the reloaded eigenmode {name} lost its frequency")
        if _magnitude(mode.DisplacementLengths) <= 0.0:
            raise RuntimeError(f"the reloaded eigenmode {name} lost its mode shape")

    print(
        "HOST-OK "
        f"nodes={len(result.NodeNumbers)} "
        f"cells={len(result.Mesh.FemMesh.Volumes)} "
        f"max_u={_magnitude(result.DisplacementLengths):.6g} mm "
        f"modes={len(eigen_names)} "
        f"f1={abs(float(reloaded_modes[eigen_names[0]].EigenmodeFrequency)):.6g} Hz "
        f"run={host_run.session.status.run_directory}",
        flush=True,
    )


def main() -> int:
    # FreeCAD keeps its own executable at argv[0], so the script path is argv[1].
    out = Path(sys.argv[2]) if len(sys.argv) > 2 else Path("/tmp/suanpan-host")
    out.mkdir(parents=True, exist_ok=True)
    try:
        check(out)
    except BaseException:
        traceback.print_exc()
        return 1
    return 0


_status = main()
if _status:
    raise SystemExit(_status)
