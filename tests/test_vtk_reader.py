"""VTK XML fixture tests for the suanPan-shaped snapshot reader."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("vtk")

from suanpan_fem.adapters.vtk.reader import read_paths
from suanpan_fem.catalog.registry import CATALOG

FIXTURES = Path(__file__).with_name("fixtures") / "vtk"


def _single(name: str) -> object:
    datasets = read_paths([FIXTURES / name])
    assert len(datasets) == 1
    return datasets[0]


def test_shared_block_and_six_component_arrays() -> None:
    dataset = _single("shared_hexa8.vtm")
    assert len(dataset.blocks) == 1
    block = dataset.blocks[0]
    assert block.block_name == "Default"
    assert len(block.points) == 8
    assert len(block.cells) == 1
    assert block.cells[0].vtk_cell_type == 12
    assert block.cells[0].point_indices == (7, 6, 5, 4, 3, 2, 1, 0)
    assert block.points[0] == (0.0, 1.0, 1.0)
    assert set(block.point_fields) == {"U", "S"}
    displacement = block.point_fields["U"]
    assert displacement.component_count == 6
    assert displacement.values[0] == pytest.approx((0.007, 0.014, 0.021, 0.0, 0.0, 0.0))
    stress = block.point_fields["S"]
    assert stress.values[0] == pytest.approx((71.0, 72.0, 73.0, 74.0, 75.0, 76.0))


def test_grouped_blocks_keep_names_and_coincident_points() -> None:
    dataset = _single("grouped_hexa8.vtm")
    assert [block.block_name for block in dataset.blocks] == ["Material 1", "Material 2"]
    first, second = dataset.blocks
    assert len(first.points) == len(second.points) == 8
    interface = {(1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (1.0, 0.0, 1.0), (1.0, 1.0, 1.0)}
    assert interface <= set(first.points)
    assert interface <= set(second.points)
    assert first.points != second.points


def test_reordered_points_cells_and_cell_data() -> None:
    dataset = _single("reordered_tetra4.vtu")
    block = dataset.blocks[0]
    assert block.cells[0].vtk_cell_type == 10
    assert block.cells[0].point_indices == (3, 2, 1, 0)
    assert block.points[0] == (0.0, 0.0, 1.0)
    assert block.cell_fields["C"].values == ((42.0,),)
    assert block.point_fields["U"].values[0] == pytest.approx((1.0, 1.1, 1.2, 0.0, 0.0, 0.0))


def test_coordinates_far_from_origin_preserve_stored_precision() -> None:
    dataset = _single("far_from_origin_tetra4.vtu")
    point = dataset.blocks[0].points[0]
    assert point == pytest.approx((1.0e6, -2.0e6, 300001.0), abs=0.5)


def test_missing_array_is_not_synthesised() -> None:
    dataset = _single("missing_array.vtu")
    assert set(dataset.blocks[0].point_fields) == {"S"}


def test_malformed_array_is_an_error() -> None:
    with pytest.raises(ValueError, match="could not read"):
        read_paths([FIXTURES / "tuple_mismatch.vtu"])


def test_out_of_range_connectivity_is_an_error() -> None:
    with pytest.raises(ValueError, match="references point 9"):
        read_paths([FIXTURES / "malformed_connectivity.vtu"])


def test_unsupported_dataset_type_is_an_error() -> None:
    with pytest.raises(ValueError, match="unsupported dataset blocks"):
        read_paths([FIXTURES / "unsupported_dataset.vtm"])


def test_partial_multiblock_reference_is_an_error() -> None:
    with pytest.raises(ValueError, match="missing or external file"):
        read_paths([FIXTURES / "partial.vtm"])


def test_unsupported_cell_type_is_preserved_and_rejected_by_the_catalog() -> None:
    dataset = _single("unsupported_cell_type.vtu")
    assert dataset.blocks[0].cells[0].vtk_cell_type == 24
    assert CATALOG.topology_for_vtk_cell_type(24) == ()
    assert CATALOG.topology_for_vtk_cell_type(10) == ("tetra4",)


def test_real_suanpan_compressed_snapshot() -> None:
    dataset = _single("suanpan_smoke/U.vtm")
    block = dataset.blocks[0]
    assert block.block_name == "Default"
    assert len(block.points) == 8
    assert block.cells[0].vtk_cell_type == 12
    assert block.cells[0].point_indices == (7, 6, 5, 4, 3, 2, 1, 0)
    displacement = block.point_fields["U"]
    assert displacement.component_count == 6
    assert displacement.values[0] == pytest.approx((0.0, 0.0, 0.0, 0.0, 0.0, 0.0))


def test_field_and_cell_data_are_preserved() -> None:
    dataset = _single("field_data.vtu")
    block = dataset.blocks[0]
    assert set(block.point_fields) == {"U"}
    assert block.cell_fields["C"].values == ((42.0,),)
    assert block.field_data["Time"].values == ((1.0,),)
    assert block.field_data["Step"].values == ((3.0,),)


def test_duplicate_cells_are_preserved_for_mapping_validation() -> None:
    dataset = _single("duplicate_cells.vtu")
    block = dataset.blocks[0]
    assert len(block.cells) == 2
    assert block.cells[0] == block.cells[1]


@pytest.mark.parametrize(
    ("reference", "message"),
    [("root.vtm", "cyclic"), ("../external.vtu", "external"), ("missing.vtu", "missing")],
)
def test_nested_vtm_validation(tmp_path, reference, message):
    folder = tmp_path / "results"
    folder.mkdir()
    (tmp_path / "external.vtu").touch()
    root = folder / "root.vtm"
    root.write_text('<R><D file="child.vtm"/></R>')
    (folder / "child.vtm").write_text(f'<R><D file="{reference}"/></R>')
    with pytest.raises(ValueError, match=message):
        read_paths([root])


def test_multiblock_reader_rejects_an_unreadable_leaf_beside_a_valid_grid(tmp_path):
    root = tmp_path / "results.vtm"
    root.write_text(
        '<VTKFile type="vtkMultiBlockDataSet" version="1.0" byte_order="LittleEndian">'
        '<vtkMultiBlockDataSet><DataSet index="0" file="good.vtu"/>'
        '<DataSet index="1" file="bad.vtu"/></vtkMultiBlockDataSet></VTKFile>'
    )
    (tmp_path / "good.vtu").write_bytes((FIXTURES / "reordered_tetra4.vtu").read_bytes())
    (tmp_path / "bad.vtu").write_text("<invalid/>")
    with pytest.raises(ValueError, match="could not read"):
        read_paths([root])
