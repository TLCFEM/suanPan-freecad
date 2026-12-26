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

"""Read suanPan VTK visualisation output back into FreeCAD result objects."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

import FreeCAD
import numpy as np
import ObjectsFem
from femresult import resulttools

from .constants import (
    DISPLACEMENT_VARIABLE,
    RECORDER_TAG_DISPLACEMENT,
    RECORDER_TAG_STRESS,
    STRESS_VARIABLE,
)
from .errors import ResultError

_RESULT_PATTERN = re.compile(r"^R(?P<tag>\d+)-(?P<variable>[A-Za-z0-9]+)-(?P<counter>\d+)\.vtm$")


@dataclass(frozen=True)
class VtkData:
    """Points and point-data arrays of one VTK visualisation record."""

    points: np.ndarray
    arrays: dict[str, np.ndarray]


def find_latest_result_file(directory: Path, recorder_tag: int, variable: str) -> Path | None:
    """Return the highest-numbered ``.vtm`` file of a recorder."""

    candidates: list[tuple[int, Path]] = []
    for path in Path(directory).glob(f"R{recorder_tag}-{variable}-*.vtm"):
        match = _RESULT_PATTERN.match(path.name)
        if match and match.group("variable") == variable:
            candidates.append((int(match.group("counter")), path))
    if not candidates:
        return None
    return max(candidates, key=lambda item: item[0])[1]


def read_vtk_data(path: Path) -> VtkData:
    """Read all unstructured-grid blocks of a ``.vtm`` file."""

    path = Path(path)
    if not path.is_file():
        raise ResultError(f"The suanPan result file does not exist: {path}")

    try:
        import vtk
        from vtk.util.numpy_support import vtk_to_numpy
    except ImportError as error:
        raise ResultError(
            "Reading suanPan results requires VTK; use a FreeCAD build with "
            "the FEM/VTK support or a suanPan build without VTK output"
        ) from error

    reader = vtk.vtkXMLMultiBlockDataReader()
    reader.SetFileName(str(path))
    reader.Update()
    output = reader.GetOutput()

    blocks = []
    if isinstance(output, vtk.vtkMultiBlockDataSet):
        for index in range(output.GetNumberOfBlocks()):
            block = output.GetBlock(index)
            if isinstance(block, vtk.vtkUnstructuredGrid):
                blocks.append(block)
    elif isinstance(output, vtk.vtkUnstructuredGrid):
        blocks.append(output)

    if not blocks:
        raise ResultError(f"No unstructured-grid data found in {path}")

    points: list[np.ndarray] = []
    arrays: dict[str, list[np.ndarray]] = {}
    for block in blocks:
        block_points_data = block.GetPoints()
        if block_points_data is None:
            continue
        block_points = np.asarray(vtk_to_numpy(block_points_data.GetData()), dtype=float)
        if block_points.size == 0:
            continue
        points.append(block_points)

        data = block.GetPointData()
        for index in range(data.GetNumberOfArrays()):
            array = data.GetArray(index)
            if array is None:
                continue
            name = array.GetName() or f"array_{index}"
            values = np.asarray(vtk_to_numpy(array), dtype=float)
            if values.ndim == 1:
                values = values.reshape(-1, 1)
            arrays.setdefault(name, []).append(values)

    if not points:
        raise ResultError(f"No points found in {path}")

    point_array = np.vstack(points)
    result: dict[str, np.ndarray] = {}
    for name, values in arrays.items():
        stacked = np.vstack(values)
        if len(stacked) != len(point_array):
            raise ResultError(
                f"Array {name!r} in {path.name} has {len(stacked)} values but "
                f"{len(point_array)} points"
            )
        result[name] = stacked

    return VtkData(points=point_array, arrays=result)


def _stress_components(stress: np.ndarray, path: Path) -> np.ndarray:
    """Return six Voigt components from 3D or 2D shell stress output.

    suanPan's ``Elastic2D`` material records plane-stress output as
    ``(XX, YY, ZZ, XY)`` while 3D materials record all six Voigt components
    ``(XX, YY, ZZ, XY, YZ, XZ)``.  Both are returned in the six-component
    layout used by FreeCAD result objects.
    """

    if stress.shape[1] >= 6:
        return stress[:, :6]
    if stress.shape[1] >= 4:
        stress6 = np.zeros((len(stress), 6), dtype=float)
        stress6[:, :4] = stress[:, :4]
        return stress6
    raise ResultError(f"The suanPan stress array in {path.name} has fewer than four components")


class _CoordinateMatcher:
    """Match VTK points to FreeCAD nodes without external dependencies."""

    def __init__(self, node_coordinates: dict[int, np.ndarray], tolerance: float):
        self.tolerance = tolerance
        self.cells: dict[tuple[int, int, int], list[tuple[int, np.ndarray]]] = {}
        self.node_ids = list(node_coordinates)
        for node_id in self.node_ids:
            coordinate = node_coordinates[node_id]
            key = self._key(coordinate)
            self.cells.setdefault(key, []).append((node_id, coordinate))

    def _key(self, point: np.ndarray) -> tuple[int, int, int]:
        return tuple(int(np.floor(value / self.tolerance)) for value in point[:3])

    def match(self, point: np.ndarray) -> int | None:
        base = self._key(point)
        best_node = None
        best_distance = self.tolerance * self.tolerance
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for node_id, coordinate in self.cells.get(
                        (base[0] + dx, base[1] + dy, base[2] + dz), ()
                    ):
                        delta = coordinate[:3] - point[:3]
                        distance = float(np.dot(delta, delta))
                        if distance <= best_distance:
                            best_distance = distance
                            best_node = node_id
        return best_node


def _tolerance(points: np.ndarray, node_coordinates: dict[int, np.ndarray]) -> float:
    coordinates = np.asarray([coordinate[:3] for coordinate in node_coordinates.values()])
    if coordinates.size == 0:
        return 1e-6
    combined = np.vstack((coordinates, points[:, :3]))
    span = float(np.linalg.norm(combined.max(axis=0) - combined.min(axis=0)))
    scale = max(span, float(np.abs(combined).max()))
    # suanPan writes VTK point coordinates as Float32.  Include the absolute
    # coordinate magnitude so that models far from the origin still match.
    return max(1e-9, scale * 1e-6)


def _map_arrays(
    points: np.ndarray,
    matcher: _CoordinateMatcher,
    values: np.ndarray,
    node_ids: list[int],
) -> dict[int, np.ndarray]:
    result = {node_id: np.zeros(values.shape[1], dtype=float) for node_id in node_ids}
    matched = 0
    matched_nodes: set[int] = set()
    for index, point in enumerate(points):
        node_id = matcher.match(point)
        if node_id is None:
            continue
        result[node_id] = values[index]
        matched += 1
        matched_nodes.add(node_id)

    if matched == 0:
        raise ResultError("None of the suanPan result points match the FreeCAD mesh")
    if matched < len(points):
        FreeCAD.Console.PrintWarning(
            f"FEM suanPan: {len(points) - matched} result point(s) could not be matched "
            "to the FreeCAD mesh and were ignored.\n"
        )
    if len(matched_nodes) < len(node_ids):
        FreeCAD.Console.PrintWarning(
            f"FEM suanPan: {len(node_ids) - len(matched_nodes)} mesh node(s) have no "
            "matching suanPan result point; zero values were used for them.\n"
        )
    return result


class ResultImporter:
    """Convert the final suanPan VTK records into a FreeCAD result object."""

    def __init__(self, analysis, solver, directory: Path, mesh_object):
        self.analysis = analysis
        self.solver = solver
        self.directory = Path(directory)
        self.mesh_object = mesh_object

    def import_results(self):
        displacement_file = find_latest_result_file(
            self.directory, RECORDER_TAG_DISPLACEMENT, DISPLACEMENT_VARIABLE
        )
        stress_file = find_latest_result_file(self.directory, RECORDER_TAG_STRESS, STRESS_VARIABLE)

        if displacement_file is None:
            raise ResultError("suanPan did not write a displacement visualisation record")

        displacement_data = read_vtk_data(displacement_file)
        displacement = self._require_array(
            displacement_data, DISPLACEMENT_VARIABLE, displacement_file
        )
        if displacement.shape[1] < 3:
            raise ResultError("The suanPan displacement array has fewer than three components")

        femmesh = self.mesh_object.FemMesh
        nodes = femmesh.Nodes
        node_ids = sorted(nodes)
        node_coordinates = {
            node_id: np.asarray([nodes[node_id].x, nodes[node_id].y, nodes[node_id].z])
            for node_id in node_ids
        }

        tolerance = _tolerance(displacement_data.points, node_coordinates)
        matcher = _CoordinateMatcher(node_coordinates, tolerance)
        displacement_by_node = _map_arrays(
            displacement_data.points, matcher, displacement[:, :3], node_ids
        )

        stress_by_node = None
        if stress_file is None:
            FreeCAD.Console.PrintWarning(
                "FEM suanPan: suanPan did not write a stress visualisation record; "
                "the result object will contain displacements only.\n"
            )
        else:
            stress_data = read_vtk_data(stress_file)
            stress = self._require_array(stress_data, STRESS_VARIABLE, stress_file)
            stress6 = _stress_components(stress, stress_file)
            stress_available = bool(np.any(np.abs(stress6) > 0.0))
            if not stress_available and np.any(np.abs(displacement[:, :3]) > 0.0):
                FreeCAD.Console.PrintWarning(
                    "FEM suanPan: the active element types do not provide stress "
                    "output; the result object will contain displacements only.\n"
                )
            else:
                stress_by_node = _map_arrays(stress_data.points, matcher, stress6, node_ids)

        return self._build_result_object(node_ids, displacement_by_node, stress_by_node)

    @staticmethod
    def _require_array(data: VtkData, name: str, path: Path) -> np.ndarray:
        try:
            return data.arrays[name]
        except KeyError as error:
            available = ", ".join(sorted(data.arrays)) or "none"
            raise ResultError(
                f"Array {name!r} is missing in {path.name}; available arrays: {available}"
            ) from error

    def _build_result_object(
        self,
        node_ids: list[int],
        displacement_by_node: dict[int, np.ndarray],
        stress_by_node: dict[int, np.ndarray] | None,
    ):
        document = self.analysis.Document
        prefix = f"suanPan_{self.solver.AnalysisType}"

        result_mesh = ObjectsFem.makeMeshResult(document, f"{prefix}_Mesh")
        result_mesh.FemMesh = self.mesh_object.FemMesh

        result = ObjectsFem.makeResultMechanical(document, f"{prefix}_Results")
        result.Mesh = result_mesh
        result.NodeNumbers = list(node_ids)
        result.Time = 1.0

        result.DisplacementVectors = [
            FreeCAD.Vector(*displacement_by_node[node_id].tolist()) for node_id in node_ids
        ]

        # suanPan stores the stress in Voigt order (11, 22, 33, 12, 23, 31),
        # so components 4 and 5 are the YZ and XZ shears, not XZ and YZ.
        components = {
            "NodeStressXX": 0,
            "NodeStressYY": 1,
            "NodeStressZZ": 2,
            "NodeStressXY": 3,
            "NodeStressYZ": 4,
            "NodeStressXZ": 5,
        }
        if stress_by_node is not None:
            for property_name, component in components.items():
                setattr(
                    result,
                    property_name,
                    [float(stress_by_node[node_id][component]) for node_id in node_ids],
                )

        self.analysis.addObject(result)

        resulttools.add_disp_apps(result)
        if stress_by_node is not None:
            resulttools.add_von_mises(result)
            resulttools.add_principal_stress_std(result)
        resulttools.fill_femresult_stats(result)

        document.recompute()
        return result
