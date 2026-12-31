"""Normalize VTK objects into framework dataset records."""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ...framework.results.model import (
    DatasetCell,
    FieldArray,
    NormalizedBlock,
    NormalizedDataset,
)

__all__ = ["normalize_block", "normalize_dataset"]


def normalize_dataset(
    path: str,
    blocks: tuple[NormalizedBlock, ...],
    metadata: Mapping[str, object] | None = None,
    field_data: Mapping[str, FieldArray] | None = None,
) -> NormalizedDataset:
    """Build a normalized dataset record."""
    return NormalizedDataset(
        path=path,
        blocks=blocks,
        field_data=dict(field_data or {}),
        metadata=dict(metadata or {}),
    )


def normalize_block(grid: object, block_id: str, block_name: str | None) -> NormalizedBlock:
    """Convert a ``vtkUnstructuredGrid`` into a normalized block.

    Read raw point IDs before asking VTK to dereference cell coordinates.
    """
    from vtkmodules.vtkCommonCore import vtkIdList

    points = tuple(
        tuple(float(value) for value in grid.GetPoint(index))
        for index in range(grid.GetNumberOfPoints())
    )
    cells: list[DatasetCell] = []
    point_ids = vtkIdList()
    for index in range(grid.GetNumberOfCells()):
        grid.GetCellPoints(index, point_ids)
        cells.append(
            DatasetCell(
                vtk_cell_type=int(grid.GetCellType(index)),
                point_indices=tuple(
                    int(point_ids.GetId(position)) for position in range(point_ids.GetNumberOfIds())
                ),
            )
        )
    _validate_cells(cells, len(points), block_id)
    point_fields = _fields(grid.GetPointData(), "PointData", len(points))
    cell_fields = _fields(grid.GetCellData(), "CellData", len(cells))
    field_data = normalize_field_data(grid.GetFieldData())
    return NormalizedBlock(
        block_id=block_id,
        block_name=block_name,
        points=points,
        cells=tuple(cells),
        point_fields=point_fields,
        cell_fields=cell_fields,
        field_data=field_data,
        block_metadata={"vtk_class": grid.GetClassName()},
    )


def _validate_cells(
    cells: Sequence[DatasetCell],
    point_count: int,
    block_id: str,
) -> None:
    """Reject empty or out-of-range cell connectivity before normalization is accepted."""
    for cell_index, cell in enumerate(cells):
        if not cell.point_indices:
            raise ValueError(f"block {block_id!r} cell {cell_index} has no point ids")
        for point_index in cell.point_indices:
            if point_index < 0 or point_index >= point_count:
                raise ValueError(
                    f"block {block_id!r} cell {cell_index} references point {point_index}, "
                    f"but the block has {point_count} points"
                )


def normalize_field_data(data: object) -> dict[str, FieldArray]:
    """Normalize dataset- or block-level ``FieldData`` arrays without association counts."""
    return _fields(data, "FieldData", None)


def _fields(data: object, association: str, tuple_count: int | None) -> dict[str, FieldArray]:
    fields: dict[str, FieldArray] = {}
    for index in range(data.GetNumberOfArrays()):
        array = data.GetArray(index)
        if array is None:
            continue
        name = array.GetName() or f"{association.lower()}_{index}"
        components = array.GetNumberOfComponents()
        values = tuple(
            tuple(
                float(array.GetComponent(tuple_index, component)) for component in range(components)
            )
            for tuple_index in range(array.GetNumberOfTuples())
        )
        if tuple_count is not None and len(values) != tuple_count:
            raise ValueError(f"array {name!r} has {len(values)} tuples, expected {tuple_count}")
        fields[name] = FieldArray(
            name=name,
            association=association,
            components=tuple(str(index) if components > 1 else name for index in range(components)),
            values=values,
            source=array.GetClassName(),
        )
    return fields
