"""Load-integration conservation and VTK mapping tests."""

from __future__ import annotations

import struct
from dataclasses import replace

import pytest
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.catalog.topology import HEXA20, QUAD4, QUAD8, TRIA3, TRIA6
from suanpan_fem.framework.compiler import compile_snapshot, facet_nodal_forces
from suanpan_fem.framework.diagnostics import Diagnostic, DiagnosticBag, Severity
from suanpan_fem.framework.model import (
    AnalysisSettings,
    CellRecord,
    DocumentIdentity,
    DocumentSnapshot,
    MaterialAssignment,
    MeshSnapshot,
    NodeRecord,
    OutputRequest,
    SectionAssignment,
    SolverPreferences,
)
from suanpan_fem.framework.results.mapping import _CellEntry, _validate_grouping, map_datasets
from suanpan_fem.framework.results.model import (
    DatasetCell,
    FieldArray,
    MappedResult,
    NormalizedBlock,
    NormalizedDataset,
)
from suanpan_fem.framework.results.recovery import recover
from suanpan_fem.framework.units import Vector3, megapascal, millimetre

from .factories import ORIGIN, hexa8_snapshot, ref


def _resultant(forces: tuple[Vector3, ...]) -> Vector3:
    total = Vector3.zero()
    for force in forces:
        total = total + force
    return total


def _moment(coordinates: list[Vector3], forces: tuple[Vector3, ...], about: Vector3) -> Vector3:
    total = Vector3.zero()
    for coordinate, force in zip(coordinates, forces, strict=True):
        total = total + (coordinate - about).cross(force)
    return total


def test_quad_pressure_conserves_force_and_moment() -> None:
    facet = QUAD4.facets[0]
    coordinates = [
        Vector3(0.0, 0.0, 0.0),
        Vector3(1.0, 0.0, 0.0),
        Vector3(1.0, 1.0, 0.0),
        Vector3(0.0, 1.0, 0.0),
    ]
    reference = Vector3(0.5, 0.5, -1.0)
    forces = facet_nodal_forces(facet, coordinates, 10.0, reference)
    total = _resultant(forces)
    assert total.x == pytest.approx(0.0)
    assert total.y == pytest.approx(0.0)
    assert total.z == pytest.approx(10.0)
    moment = _moment(coordinates, forces, Vector3.zero())
    assert moment.x == pytest.approx(5.0)
    assert moment.y == pytest.approx(-5.0)
    assert moment.z == pytest.approx(0.0)


def test_triangle_pressure_conserves_force() -> None:
    facet = TRIA3.facets[0]
    coordinates = [
        Vector3(0.0, 0.0, 0.0),
        Vector3(1.0, 0.0, 0.0),
        Vector3(0.0, 1.0, 0.0),
    ]
    forces = facet_nodal_forces(facet, coordinates, 10.0, Vector3(0.0, 0.0, -1.0))
    total = _resultant(forces)
    assert total.z == pytest.approx(5.0)
    for force in forces:
        assert force.z == pytest.approx(5.0 / 3.0)


def test_warped_quad_pressure_matches_projected_area() -> None:
    facet = QUAD4.facets[0]
    coordinates = [
        Vector3(0.0, 0.0, 0.0),
        Vector3(1.0, 0.0, 0.0),
        Vector3(1.0, 1.0, 0.1),
        Vector3(0.0, 1.0, 0.0),
    ]
    reference = Vector3(0.5, 0.5, -1.0)
    forces = facet_nodal_forces(facet, coordinates, 10.0, reference)
    total = _resultant(forces)
    # A constant pressure over a non-planar patch has a vertical resultant equal to the
    # pressure times the projected area, independent of the triangulation.
    assert total.z == pytest.approx(10.0)
    assert all(force.norm() < 5.0 for force in forces)


def test_pressure_direction_follows_outward_reference() -> None:
    facet = QUAD4.facets[0]
    coordinates = [
        Vector3(0.0, 0.0, 0.0),
        Vector3(1.0, 0.0, 0.0),
        Vector3(1.0, 1.0, 0.0),
        Vector3(0.0, 1.0, 0.0),
    ]
    above = facet_nodal_forces(facet, coordinates, 10.0, Vector3(0.5, 0.5, 1.0))
    assert _resultant(above).z == pytest.approx(-10.0)


def test_quadratic_triangle_pressure_conserves_force_and_moment() -> None:
    facet = TRIA6.facets[0]
    coordinates = [
        Vector3(0.0, 0.0, 0.0),
        Vector3(1.0, 0.0, 0.0),
        Vector3(0.0, 1.0, 0.0),
        Vector3(0.5, 0.0, 0.0),
        Vector3(0.5, 0.5, 0.0),
        Vector3(0.0, 0.5, 0.0),
    ]
    forces = facet_nodal_forces(facet, coordinates, 10.0, None)
    total = _resultant(forces)
    assert total.x == pytest.approx(0.0)
    assert total.y == pytest.approx(0.0)
    assert total.z == pytest.approx(5.0)
    # The serendipity corner shape functions integrate to zero over a constant field; the
    # midside nodes carry equal shares of the resulting force.
    for force in forces[:3]:
        assert force.z == pytest.approx(0.0)
    for force in forces[3:]:
        assert force.z == pytest.approx(5.0 / 3.0)
    moment = _moment(coordinates, forces, Vector3.zero())
    assert moment.x == pytest.approx(5.0 / 3.0)
    assert moment.y == pytest.approx(-5.0 / 3.0)
    assert moment.z == pytest.approx(0.0)


def test_quadratic_quad_pressure_conserves_force_and_moment() -> None:
    facet = QUAD8.facets[0]
    coordinates = [
        Vector3(0.0, 0.0, 0.0),
        Vector3(2.0, 0.0, 0.0),
        Vector3(2.0, 1.0, 0.0),
        Vector3(0.0, 1.0, 0.0),
        Vector3(1.0, 0.0, 0.0),
        Vector3(2.0, 0.5, 0.0),
        Vector3(1.0, 1.0, 0.0),
        Vector3(0.0, 0.5, 0.0),
    ]
    forces = facet_nodal_forces(facet, coordinates, 10.0, Vector3(1.0, 0.5, -1.0))
    total = _resultant(forces)
    assert total.x == pytest.approx(0.0)
    assert total.y == pytest.approx(0.0)
    assert total.z == pytest.approx(20.0)
    for force in forces[:4]:
        assert force.z == pytest.approx(-20.0 / 12.0)
    for force in forces[4:]:
        assert force.z == pytest.approx(20.0 / 3.0)
    moment = _moment(coordinates, forces, Vector3.zero())
    assert moment.x == pytest.approx(10.0)
    assert moment.y == pytest.approx(-20.0)
    assert moment.z == pytest.approx(0.0)


def test_hexa20_face_pressure_conserves_force_and_moment() -> None:
    # Canonical 20-node hexahedron coordinates for the unit cube.
    unit = {
        0: Vector3(0.0, 0.0, 0.0),
        1: Vector3(1.0, 0.0, 0.0),
        2: Vector3(1.0, 1.0, 0.0),
        3: Vector3(0.0, 1.0, 0.0),
        4: Vector3(0.0, 0.0, 1.0),
        5: Vector3(1.0, 0.0, 1.0),
        6: Vector3(1.0, 1.0, 1.0),
        7: Vector3(0.0, 1.0, 1.0),
        8: Vector3(0.5, 0.0, 0.0),
        9: Vector3(1.0, 0.5, 0.0),
        10: Vector3(0.5, 1.0, 0.0),
        11: Vector3(0.0, 0.5, 0.0),
        12: Vector3(0.5, 0.0, 1.0),
        13: Vector3(1.0, 0.5, 1.0),
        14: Vector3(0.5, 1.0, 1.0),
        15: Vector3(0.0, 0.5, 1.0),
        16: Vector3(0.0, 0.0, 0.5),
        17: Vector3(1.0, 0.0, 0.5),
        18: Vector3(1.0, 1.0, 0.5),
        19: Vector3(0.0, 1.0, 0.5),
    }
    facet = HEXA20.facets[0]
    coordinates = [unit[index] for index in facet.node_indices]
    forces = facet_nodal_forces(facet, coordinates, 10.0, Vector3(0.5, 0.5, 0.5))
    total = _resultant(forces)
    assert total.x == pytest.approx(0.0)
    assert total.y == pytest.approx(0.0)
    assert total.z == pytest.approx(-10.0)
    moment = _moment(coordinates, forces, Vector3(0.5, 0.5, 0.0))
    assert moment.x == pytest.approx(0.0)
    assert moment.y == pytest.approx(0.0)
    assert moment.z == pytest.approx(0.0)


# --------------------------------------------------------------------------------------------------
# mapping


def _suanpan_style_block(
    points: tuple[tuple[float, float, float], ...],
    array_name: str,
    values: tuple[tuple[float, ...], ...],
    block_name: str = "Default",
) -> NormalizedBlock:
    return NormalizedBlock(
        block_id="0",
        block_name=block_name,
        points=points,
        cells=(DatasetCell(vtk_cell_type=12, point_indices=(7, 6, 5, 4, 3, 2, 1, 0)),),
        point_fields={
            array_name: FieldArray(
                name=array_name,
                association="PointData",
                components=tuple(str(index) for index in range(6)),
                values=values,
            )
        },
    )


def _compiled_hexa8(*outputs: str):
    return compile_snapshot(hexa8_snapshot(outputs=outputs), CATALOG)


def test_mapping_is_independent_of_point_order() -> None:
    compiled = _compiled_hexa8("U")
    manifest = compiled.manifest
    coordinates = {node["framework_id"]: node["coordinates"] for node in manifest["nodes"]}
    reversed_points = tuple(
        tuple(coordinates[node][axis] for axis in range(3))
        for node in sorted(coordinates, reverse=True)
    )
    u_values = tuple((10.0 * i, 20.0 * i, 30.0 * i, 0.0, 0.0, 0.0) for i in range(8))
    dataset = NormalizedDataset(
        path="results/U.vtm",
        blocks=(_suanpan_style_block(reversed_points, "U", u_values),),
    )
    result, diagnostics = map_datasets((dataset,), manifest, CATALOG)
    assert [item.render() for item in diagnostics] == []
    displacement = result.fields["U"]
    assert len(displacement.values) == 8
    # Node "8" is the first VTK point.
    assert displacement.values["8"].value == pytest.approx((0.0, 0.0, 0.0))
    assert displacement.values["1"].value == pytest.approx((70.0, 140.0, 210.0))


def test_stress_recovery_orders_components_like_freecad() -> None:
    compiled = _compiled_hexa8("S")
    manifest = compiled.manifest
    coordinates = {node["framework_id"]: node["coordinates"] for node in manifest["nodes"]}
    reversed_points = tuple(
        tuple(coordinates[node][axis] for axis in range(3))
        for node in sorted(coordinates, reverse=True)
    )
    s_values = tuple((float(i), i + 0.1, i + 0.2, i + 0.3, i + 0.4, i + 0.5) for i in range(8))
    dataset = NormalizedDataset(
        path="results/S.vtm",
        blocks=(_suanpan_style_block(reversed_points, "S", s_values),),
    )
    result, diagnostics = map_datasets((dataset,), manifest, CATALOG)
    assert [item.render() for item in diagnostics] == []
    stress = result.fields["S"]
    assert stress.values["8"].value == pytest.approx((0.0, 0.1, 0.2, 0.3, 0.5, 0.4))
    assert stress.values["1"].value == pytest.approx((7.0, 7.1, 7.2, 7.3, 7.5, 7.4))


def test_missing_output_array_is_reported() -> None:
    compiled = _compiled_hexa8("U")
    manifest = compiled.manifest
    coordinates = {node["framework_id"]: node["coordinates"] for node in manifest["nodes"]}
    reversed_points = tuple(
        tuple(coordinates[node][axis] for axis in range(3))
        for node in sorted(coordinates, reverse=True)
    )
    dataset = NormalizedDataset(
        path="results/U.vtm",
        blocks=(
            NormalizedBlock(
                block_id="0",
                block_name="Default",
                points=reversed_points,
                cells=(DatasetCell(vtk_cell_type=12, point_indices=(7, 6, 5, 4, 3, 2, 1, 0)),),
                point_fields={},
            ),
        ),
    )
    _result, diagnostics = map_datasets((dataset,), manifest, CATALOG)
    codes = {diagnostic.code for diagnostic in diagnostics}
    assert "map.output.missing" in codes


def test_duplicate_vtk_cells_are_rejected() -> None:
    compiled = _compiled_hexa8("U")
    manifest = compiled.manifest
    coordinates = {node["framework_id"]: node["coordinates"] for node in manifest["nodes"]}
    reversed_points = tuple(
        tuple(coordinates[node][axis] for axis in range(3))
        for node in sorted(coordinates, reverse=True)
    )
    u_values = tuple((0.0,) * 6 for _ in range(8))
    dataset = NormalizedDataset(
        path="results/U.vtm",
        blocks=(
            NormalizedBlock(
                block_id="0",
                block_name="Default",
                points=reversed_points,
                cells=(
                    DatasetCell(vtk_cell_type=12, point_indices=(7, 6, 5, 4, 3, 2, 1, 0)),
                    DatasetCell(vtk_cell_type=12, point_indices=(7, 6, 5, 4, 3, 2, 1, 0)),
                ),
                point_fields={
                    "U": FieldArray(
                        name="U",
                        association="PointData",
                        components=tuple(str(index) for index in range(6)),
                        values=u_values,
                    )
                },
            ),
        ),
    )
    _result, diagnostics = map_datasets((dataset,), manifest, CATALOG)
    codes = {diagnostic.code for diagnostic in diagnostics}
    assert "map.cell.duplicate" in codes


def _entry(cell: str, material: str) -> _CellEntry:
    return _CellEntry(1, cell, "hexa8", (1, 2, 3, 4, 5, 6, 7, 8), material, None)


def test_shared_grouping_rejects_multiple_populated_blocks() -> None:
    bag = DiagnosticBag()
    entries = [_entry("1", "m1"), _entry("2", "m2")]
    _validate_grouping("results/U.vtm", "shared", {"0": entries[:1], "1": entries[1:]}, bag)
    assert {item.code for item in bag.items} == {"map.grouping.shared"}


def test_material_grouping_rejects_mixed_blocks() -> None:
    bag = DiagnosticBag()
    entries = [_entry("1", "m1"), _entry("2", "m2")]
    _validate_grouping("results/S.vtm", "material", {"0": entries}, bag)
    assert {item.code for item in bag.items} == {"map.grouping.material"}


def test_element_grouping_requires_one_source_cell_per_block() -> None:
    bag = DiagnosticBag()
    entries = [_entry("1", "m1"), _entry("2", "m1")]
    _validate_grouping("results/S.vtm", "element", {"0": entries}, bag)
    assert {item.code for item in bag.items} == {"map.grouping.element"}


def test_matching_grouping_is_accepted() -> None:
    bag = DiagnosticBag()
    entries = [_entry("1", "m1"), _entry("2", "m2")]
    _validate_grouping("results/S.vtm", "material", {"0": entries[:1], "1": entries[1:]}, bag)
    assert bag.items == ()


def test_recovery_retains_mapping_diagnostics_once() -> None:
    warning = Diagnostic(Severity.WARNING, "map.output.discontinuous", "distinct grouped values")
    mapped = MappedResult(fields={}, node_count=1, cell_count=1, diagnostics=(warning,))
    recovered = recover(mapped, {}, CATALOG)
    assert [item.code for item in recovered.diagnostics] == ["map.output.discontinuous"]


def _quadratic_snapshot(
    topology_key: str,
    coordinates: dict[str, tuple[float, float, float]],
    *,
    dimension: int,
):
    nodes = tuple(
        NodeRecord(ref("node", key), value, int(key), ORIGIN) for key, value in coordinates.items()
    )
    cell = CellRecord(
        ref("cell", "1"),
        topology_key,
        1,
        tuple(coordinates),
        ORIGIN,
    )
    mesh = MeshSnapshot("mesh", dimension, nodes, (cell,))
    parameters: dict[str, object] = {
        "young_modulus": megapascal.quantity(210_000.0),
        "poissons_ratio": 0.3,
    }
    if dimension == 2:
        parameters["plane_type"] = 0
    material = MaterialAssignment(
        ref("material", "1"),
        "linear_elastic",
        parameters,
        ("1",),
        ORIGIN,
    )
    section = (
        SectionAssignment(
            ref("section", "1"),
            "shell_thickness",
            {"thickness": millimetre.quantity(2.0)},
            ("1",),
            ORIGIN,
        ),
    )
    analysis = AnalysisSettings(
        "linear_static",
        (OutputRequest("U"), OutputRequest("S"), OutputRequest("E")),
        dimension,
    )
    return DocumentSnapshot(
        DocumentIdentity("doc", "Document", "26.3"),
        mesh,
        (),
        (material,),
        section if dimension == 2 else (),
        (),
        (),
        analysis,
        SolverPreferences("suanPan"),
    )


_QUADRATIC_COORDINATES = {
    "tria6": (
        {
            "1": (0.0, 0.0, 0.0),
            "2": (1.0, 0.0, 0.0),
            "3": (0.0, 1.0, 0.0),
            "4": (0.5, 0.0, 0.0),
            "5": (0.5, 0.5, 0.0),
            "6": (0.0, 0.5, 0.0),
        },
        2,
        22,
    ),
    "quad8": (
        {
            "1": (0.0, 0.0, 0.0),
            "2": (1.0, 0.0, 0.0),
            "3": (1.0, 1.0, 0.0),
            "4": (0.0, 1.0, 0.0),
            "5": (0.5, 0.0, 0.0),
            "6": (1.0, 0.5, 0.0),
            "7": (0.5, 1.0, 0.0),
            "8": (0.0, 0.5, 0.0),
        },
        2,
        23,
    ),
    "hexa20": (
        {
            "1": (0.0, 0.0, 0.0),
            "2": (1.0, 0.0, 0.0),
            "3": (1.0, 1.0, 0.0),
            "4": (0.0, 1.0, 0.0),
            "5": (0.0, 0.0, 1.0),
            "6": (1.0, 0.0, 1.0),
            "7": (1.0, 1.0, 1.0),
            "8": (0.0, 1.0, 1.0),
            "9": (0.5, 0.0, 0.0),
            "10": (1.0, 0.5, 0.0),
            "11": (0.5, 1.0, 0.0),
            "12": (0.0, 0.5, 0.0),
            "13": (0.5, 0.0, 1.0),
            "14": (1.0, 0.5, 1.0),
            "15": (0.5, 1.0, 1.0),
            "16": (0.0, 0.5, 1.0),
            "17": (0.0, 0.0, 0.5),
            "18": (1.0, 0.0, 0.5),
            "19": (1.0, 1.0, 0.5),
            "20": (0.0, 1.0, 0.5),
        },
        3,
        25,
    ),
}


@pytest.mark.parametrize("topology_key", ["tria6", "quad8", "hexa20"])
def test_quadratic_vtk_mapping_matches_by_connectivity_and_recovers_fields(
    topology_key: str,
) -> None:
    coordinates, dimension, vtk_type = _QUADRATIC_COORDINATES[topology_key]
    compiled = compile_snapshot(
        _quadratic_snapshot(topology_key, coordinates, dimension=dimension), CATALOG
    )
    assert not compiled.diagnostics
    manifest = compiled.manifest
    node_ids = tuple(coordinates)
    reversed_points = tuple(coordinates[node] for node in reversed(node_ids))
    storage_values = tuple(
        tuple(float(node) * 10.0 + component for component in range(6))
        for node in reversed(node_ids)
    )
    datasets = []
    for key in ("U", "S", "E"):
        datasets.append(
            NormalizedDataset(
                path=f"results/{key}.vtm",
                blocks=(
                    NormalizedBlock(
                        block_id="0",
                        block_name="Default",
                        points=reversed_points,
                        cells=(
                            DatasetCell(
                                vtk_cell_type=vtk_type,
                                point_indices=tuple(reversed(range(len(node_ids)))),
                            ),
                        ),
                        point_fields={
                            key: FieldArray(
                                name=key,
                                association="PointData",
                                components=tuple(str(index) for index in range(6)),
                                values=storage_values,
                            )
                        },
                    ),
                ),
            )
        )
    result, diagnostics = map_datasets(tuple(datasets), manifest, CATALOG)
    assert [item.render() for item in diagnostics] == []
    for node in node_ids:
        base = float(node) * 10.0
        assert result.fields["U"].values[node].value == pytest.approx(
            (base, base + 1.0, base + 2.0)
        )
        assert result.fields["S"].values[node].value == pytest.approx(
            (base, base + 1.0, base + 2.0, base + 3.0, base + 5.0, base + 4.0)
        )
        assert result.fields["E"].values[node].value == pytest.approx(
            (base, base + 1.0, base + 2.0, base + 3.0, base + 5.0, base + 4.0)
        )
    recovered = recover(result, manifest, CATALOG)
    assert not recovered.diagnostics
    assert set(recovered.fields) == {"U", "S", "E"}


def test_grouped_blocks_preserve_interface_values() -> None:
    manifest = {
        "nodes": [
            {"tag": 1, "framework_id": "1", "coordinates": [0.0, 0.0, 0.0]},
            {"tag": 2, "framework_id": "2", "coordinates": [1.0, 0.0, 0.0]},
            {"tag": 3, "framework_id": "3", "coordinates": [1.0, 1.0, 0.0]},
            {"tag": 4, "framework_id": "4", "coordinates": [0.0, 1.0, 0.0]},
        ],
        "cells": [
            {
                "tag": 1,
                "framework_id": "1",
                "topology": "tria3",
                "connectivity": [1, 2, 3],
                "material": "m1",
            },
            {
                "tag": 2,
                "framework_id": "2",
                "topology": "tria3",
                "connectivity": [1, 3, 4],
                "material": "m2",
            },
        ],
        "outputs": [
            {
                "key": "U",
                "vtk_array_name": "U",
                "association": "PointData",
                "components": ["UX", "UY", "UZ"],
                "source_component_indices": [0, 1, 2],
                "grouping": "material",
                "recovery": "point_direct",
                "relative_path": "results/U.vtm",
            }
        ],
    }

    def block(name: str, points: tuple[tuple[float, float, float], ...], values):
        return NormalizedBlock(
            block_id=name,
            block_name=name,
            points=points,
            cells=(DatasetCell(vtk_cell_type=5, point_indices=(0, 1, 2)),),
            point_fields={
                "U": FieldArray(
                    name="U",
                    association="PointData",
                    components=tuple(str(index) for index in range(6)),
                    values=values,
                )
            },
        )

    coordinates = {
        1: (0.0, 0.0, 0.0),
        2: (1.0, 0.0, 0.0),
        3: (1.0, 1.0, 0.0),
        4: (0.0, 1.0, 0.0),
    }

    def values_for(nodes: tuple[int, ...], scale: float):
        return tuple((scale * node, 0.0, 0.0, 0.0, 0.0, 0.0) for node in nodes)

    dataset = NormalizedDataset(
        path="results/U.vtm",
        blocks=(
            block(
                "Material 1",
                tuple(coordinates[node] for node in (1, 2, 3)),
                values_for((1, 2, 3), 1.0),
            ),
            block(
                "Material 2",
                tuple(coordinates[node] for node in (1, 3, 4)),
                values_for((1, 3, 4), 10.0),
            ),
        ),
    )
    result, diagnostics = map_datasets((dataset,), manifest, CATALOG)
    assert [item.code for item in diagnostics] == ["map.output.discontinuous"]
    displacement = result.fields["U"].values
    assert displacement["1"].block_values == {
        "Material 1": (1.0, 0.0, 0.0),
        "Material 2": (10.0, 0.0, 0.0),
    }
    assert displacement["1"].value is None
    assert displacement["3"].value is None
    assert displacement["2"].value == pytest.approx((2.0, 0.0, 0.0))
    assert displacement["4"].value == pytest.approx((40.0, 0.0, 0.0))


@pytest.mark.parametrize(
    ("raw", "code"),
    [
        ((1.0, 2.0), "map.output.components"),
        ((float("nan"), 2.0, 3.0, 0.0, 0.0, 0.0), "map.output.nonfinite"),
        ((1.0, float("inf"), 3.0, 0.0, 0.0, 0.0), "map.output.nonfinite"),
    ],
)
def test_bad_result_tuple_is_not_padded_or_published(raw, code):
    manifest = _compiled_hexa8("U").manifest
    points = tuple(tuple(node["coordinates"]) for node in manifest["nodes"])
    block = _suanpan_style_block(points, "U", (raw,) * 8)
    result, diagnostics = map_datasets(
        (NormalizedDataset("results/U.vtm", (block,)),), manifest, CATALOG
    )
    assert code in {item.code for item in diagnostics}
    assert not result.fields["U"].values


@pytest.mark.parametrize("indices", [[], [-1, 1, 2], [0, 1], [0, 1, 2, 3]])
def test_bad_component_selection(indices):
    manifest = _compiled_hexa8("U").manifest
    manifest["outputs"][0]["source_component_indices"] = indices
    _, diagnostics = map_datasets((), manifest, CATALOG)
    assert "map.output.components" in {item.code for item in diagnostics}


def test_wrong_directory_suffix_cannot_supply_a_result():
    manifest = _compiled_hexa8("U").manifest
    dataset = NormalizedDataset("old-results/U.vtm", ())
    _, diagnostics = map_datasets((dataset,), manifest, CATALOG)
    assert "map.output.dataset" in {item.code for item in diagnostics}


def test_matching_node_set_cannot_hide_scrambled_local_connectivity():
    manifest = _compiled_hexa8("U").manifest
    points = tuple(tuple(node["coordinates"]) for node in reversed(manifest["nodes"]))
    block = _suanpan_style_block(points, "U", ((0.0,) * 6,) * 8)
    scrambled = DatasetCell(12, (7, 6, 4, 5, 3, 2, 1, 0))
    dataset = NormalizedDataset("results/U.vtm", (replace(block, cells=(scrambled,)),))
    _, diagnostics = map_datasets((dataset,), manifest, CATALOG)
    assert "map.cell.unmatched" in {item.code for item in diagnostics}


@pytest.mark.parametrize("offset", [1000000.01, 100000000.01])
def test_float32_rounding_allows_translation_but_rejects_collapsed_nodes(offset):
    manifest = _compiled_hexa8("U").manifest
    points = []
    for node in reversed(manifest["nodes"]):
        node["coordinates"][0] += offset
        points.append(struct.unpack("3f", struct.pack("3f", *node["coordinates"])))
    block = _suanpan_style_block(tuple(points), "U", ((0.0,) * 6,) * 8)
    dataset = NormalizedDataset("results/U.vtm", (block,))
    _, diagnostics = map_datasets((dataset,), manifest, CATALOG)
    if len(set(points)) == len(points):
        assert not diagnostics
    else:
        assert "map.point.unmatched" in {item.code for item in diagnostics}


def test_one_material_cannot_be_split_across_projected_blocks():
    bag = DiagnosticBag()
    blocks = {"0": [_entry("1", "m")], "1": [_entry("2", "m")]}
    _validate_grouping("results/S.vtm", "material", blocks, bag)
    assert [item.code for item in bag.items] == ["map.grouping.material"]


def test_beam_joint_preserves_member_identity_and_local_forces():
    output = CATALOG.output("S", ["beam.b21"])
    declaration = {
        **output.result_contract(),
        "key": "S",
        "grouping": "element",
        "relative_path": "S.vtm",
    }
    manifest = {
        "nodes": [
            {"tag": i, "framework_id": str(i), "coordinates": [float(i), 0.0, 0.0]}
            for i in (1, 2, 3)
        ],
        "cells": [
            {
                "tag": i,
                "framework_id": f"member-{i}",
                "topology": "line2",
                "formulation": "beam.b21",
                "connectivity": [i, i + 1],
            }
            for i in (1, 2)
        ],
        "outputs": [declaration],
    }
    dataset = NormalizedDataset(
        "S.vtm",
        tuple(
            NormalizedBlock(
                block_id=f"block-{3 - i}",
                block_name=None,
                points=((float(i), 0.0, 0.0), (float(i + 1), 0.0, 0.0)),
                cells=(DatasetCell(3, (0, 1)),),
                point_fields={
                    "S": FieldArray(
                        "S",
                        "PointData",
                        tuple("012345"),
                        ((float(i), 3.0, 0.0, 0.0, 0.0, 0.0),) * 2,
                    )
                },
            )
            for i in (2, 1)
        ),
    )
    mapped, diagnostics = map_datasets((dataset,), manifest, CATALOG)
    assert not diagnostics
    field = recover(mapped, manifest, CATALOG).fields["S"]
    assert "2" not in field.values
    assert field.block_values["2"] == {"member-1": (1.0, 3.0), "member-2": (2.0, 3.0)}
    for invalid in (
        {"component_units": ["Pa", "Pa"]},
        {"grouping": "shared"},
        {**CATALOG.output("S").result_contract(), "component_units": None},
    ):
        changed = {**manifest, "outputs": [{**declaration, **invalid}]}
        _, diagnostics = map_datasets((dataset,), changed, CATALOG)
        assert diagnostics[0].code == "map.output.contract"
