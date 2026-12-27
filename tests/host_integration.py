"""Headless FreeCAD/suanPan host integration checks.

Run this script with ``freecadcmd``::

    PYTHONPATH=/path/to/repo freecadcmd tests/host_integration.py /tmp/host-run

It builds a small linear tetrahedral analysis, extracts it, runs suanPan, publishes a
native result object, saves the document, and reloads it to verify that the result
properties survive. The script prints ``HOST-OK`` and exits with code 0 on success.
"""

from __future__ import annotations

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
    _check_unsupported_member(document, analysis, executable, out)
    _check_detached_import(host_run, out)

    path = out / "host_model.FCStd"
    document.saveAs(str(path))
    FreeCAD.closeDocument(document.Name)
    reloaded = FreeCAD.openDocument(str(path))
    results = _result_objects(reloaded)
    if not results:
        raise RuntimeError("the result object did not survive a save/reload cycle")
    result = next((obj for obj in results if obj.Name == result_name), results[0])
    if not result.NodeNumbers or not result.DisplacementVectors:
        raise RuntimeError("the reloaded result object lost its data")
    if result.Mesh.FemMesh.NodeCount != len(result.NodeNumbers):
        raise RuntimeError("the reloaded result mesh does not match its node values")
    if _magnitude(result.DisplacementLengths) <= 0.0:
        raise RuntimeError("the reloaded displacement is all zero")

    print(
        "HOST-OK "
        f"nodes={len(result.NodeNumbers)} "
        f"cells={len(result.Mesh.FemMesh.Volumes)} "
        f"max_u={_magnitude(result.DisplacementLengths):.6g} mm "
        f"max_vm={_magnitude(result.vonMises):.6g} MPa "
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
