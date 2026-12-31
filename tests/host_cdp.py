"""Run the saved CDP specimen through the complete FreeCAD solver and publisher."""

from __future__ import annotations

import math
import sys
import traceback
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_REPO))


def check(out: Path) -> None:
    import FreeCAD
    import vtk
    from suanpan_fem.adapters.freecad.hostrun import run_blocking

    path = _REPO / "examples" / "cdp_double_edge_notched_specimen.FCStd"
    document = FreeCAD.openDocument(str(path))
    try:
        _, outcome = run_blocking(document, document.Analysis, parent_directory=out)
        if not outcome.succeeded:
            raise RuntimeError("\n".join(item.render() for item in outcome.diagnostics))
        if outcome.analysis_time != 2.0:
            raise AssertionError(f"CDP stopped at {outcome.analysis_time} s")
        log = outcome.inventory.log_path.read_text(encoding="utf-8")
        if log.count("Current Analysis Time:") != 1000:
            raise AssertionError("CDP did not complete 1000 fixed increments")
        result = outcome.published
        if result.Mesh.FemMesh.FaceCount != 1024 or len(result.NodeNumbers) != 1097:
            raise AssertionError("incomplete CDP result mesh")

        pipeline = document.getObject(result.Name + "_Fields")
        grid = pipeline.Data
        damage = grid.GetPointData().GetArray("DT")
        if damage.GetNumberOfComponents() != 1 or damage.GetNumberOfTuples() != 1097:
            raise AssertionError("DT must be a scalar on every result point")
        for node, value in zip(result.NodeNumbers, result.DT, strict=True):
            if not math.isfinite(value) or value != damage.GetValue(node - 1):
                raise AssertionError(f"misaligned tensile damage at node {node}")
        for node in (9, 2):
            if not math.isclose(damage.GetValue(node - 1), 0.48807172, rel_tol=1e-5):
                raise AssertionError(f"unexpected notch damage at node {node}")
        mapper = vtk.vtkDataSetMapper()
        mapper.SetInputData(grid)
        mapper.SetScalarModeToUsePointFieldData()
        mapper.SelectColorArray("DT")
        mapper.SetScalarRange(damage.GetRange())
        colors = mapper.MapScalars(1.0)
        if colors.GetNumberOfTuples() != 1097 or colors.GetTuple(8) == colors.GetTuple(12):
            raise AssertionError("DT must color the notch and undamaged corner differently")

        # suanPan 4.4.1 dens_f.supan without element deletion, in mm and MPa.
        # Check the free response at both notch tips as well as the driven corner.
        for node, ux, uy, sxx in (
            (9, -0.00553858882, 0.00112590290, -2.47094913),
            (2, -0.01096141118, 0.09887409710, -2.47094913),
            (13, -0.0165, 0.1, -0.36138058),
        ):
            index = list(result.NodeNumbers).index(node)
            vector = result.DisplacementVectors[index]
            actual = (vector.x, vector.y, result.NodeStressXX[index])
            expected = (ux, uy, sxx)
            if not all(
                math.isclose(x, y, rel_tol=1e-5, abs_tol=1e-8)
                for x, y in zip(actual, expected, strict=True)
            ):
                raise AssertionError(f"node {node} returned {actual}, expected {expected}")
    finally:
        FreeCAD.closeDocument(document.Name)


try:
    check(Path(sys.argv[2]))
except BaseException:
    traceback.print_exc()
    raise SystemExit(1) from None
print("HOST-OK", flush=True)
