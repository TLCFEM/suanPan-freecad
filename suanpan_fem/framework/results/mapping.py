"""Map normalized VTK datasets onto the source mesh using the run manifest."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from ..diagnostics import Diagnostic, DiagnosticBag
from .model import (
    FieldArray,
    MappedField,
    MappedResult,
    MappedValue,
    NormalizedDataset,
)

__all__ = ["map_datasets"]

if TYPE_CHECKING:
    from ...catalog.registry import CapabilityCatalog


@dataclass(frozen=True, slots=True)
class _NodeEntry:
    tag: int
    framework_id: str
    coordinates: tuple[float, float, float]


@dataclass(frozen=True, slots=True)
class _CellEntry:
    tag: int
    framework_id: str
    topology: str
    connectivity: tuple[int, ...]
    material: str | None = None
    section: str | None = None


class _CoordinateIndex:
    def __init__(self, entries: Sequence[_NodeEntry], tolerance: float) -> None:
        self._tolerance = tolerance
        self._buckets: dict[tuple[int, int, int], list[_NodeEntry]] = {}
        for entry in entries:
            self._buckets.setdefault(self._key(entry.coordinates), []).append(entry)

    def _key(self, point: tuple[float, float, float]) -> tuple[int, int, int]:
        return (
            math.floor(point[0] / self._tolerance),
            math.floor(point[1] / self._tolerance),
            math.floor(point[2] / self._tolerance),
        )

    def match(self, point: tuple[float, float, float]) -> _NodeEntry | None:
        if not all(math.isfinite(value) for value in point):
            return None
        cx, cy, cz = self._key(point)
        matches: dict[str, _NodeEntry] = {}
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    for entry in self._buckets.get((cx + dx, cy + dy, cz + dz), ()):
                        if _distance(entry.coordinates, point) <= self._tolerance:
                            matches[entry.framework_id] = entry
        if len(matches) == 1:
            return next(iter(matches.values()))
        return None


def map_datasets(
    datasets: tuple[NormalizedDataset, ...],
    manifest: Mapping[str, object],
    catalog: CapabilityCatalog,
) -> tuple[MappedResult, tuple[Diagnostic, ...]]:
    """Map every point and cell of *datasets* onto the manifest's source mesh."""
    bag = DiagnosticBag()
    node_entries = _node_entries(manifest)
    cell_entries = _cell_entries(manifest)
    tolerance = _coordinate_tolerance(node_entries)
    index = _CoordinateIndex(node_entries, tolerance)
    cells_by_nodes: dict[frozenset[int], list[_CellEntry]] = {}
    for cell in cell_entries:
        cells_by_nodes.setdefault(frozenset(cell.connectivity), []).append(cell)
    framework_by_tag = {entry.tag: entry.framework_id for entry in node_entries}

    grouping_by_path = {
        str(declaration.get("relative_path", "")): str(declaration.get("grouping", "shared"))
        for declaration in _list_of_dicts(manifest.get("outputs"))
    }
    dataset_maps: dict[str, _DatasetMap] = {}
    for dataset in datasets:
        grouping = next(
            (
                value
                for relative, value in grouping_by_path.items()
                if _path_matches(dataset.path, relative)
            ),
            None,
        )
        dataset_maps[dataset.path] = _map_dataset(
            dataset, index, cells_by_nodes, catalog, framework_by_tag, grouping, bag
        )

    fields: dict[str, MappedField] = {}
    output_declarations = _list_of_dicts(manifest.get("outputs"))
    for declaration in output_declarations:
        key = str(declaration["key"])
        array_name = str(declaration["vtk_array_name"])
        association = str(declaration["association"])
        components = tuple(str(item) for item in _sequence(declaration["components"]))
        source_indices = tuple(
            int(item) for item in _sequence(declaration["source_component_indices"])
        )
        grouping = str(declaration["grouping"])
        recovery = str(declaration["recovery"])
        relative_path = str(declaration.get("relative_path", ""))
        if not components or len(source_indices) != len(components) or min(source_indices) < 0:
            bag.error("map.output.components", f"invalid component selection for {key!r}")
            continue
        if association != "PointData":
            bag.error(
                "map.output.association",
                f"output {key!r} declares unsupported association {association!r}",
            )
            continue
        matching = [dataset for dataset in datasets if _path_matches(dataset.path, relative_path)]
        if not matching:
            bag.error(
                "map.output.dataset",
                f"output {key!r} expects {relative_path!r} but no dataset with that path was read",
            )
            continue
        values: dict[str, list[tuple[tuple[float, ...], str]]] = {}
        expected_nodes: set[str] = set()
        for dataset in matching:
            mapping = dataset_maps[dataset.path]
            expected_nodes.update(mapping.expected_nodes)
            for block in dataset.blocks:
                if not block.cells:
                    continue
                field = block.point_fields.get(array_name)
                if field is None:
                    bag.error(
                        "map.output.missing",
                        f"block {block.block_id!r} of {dataset.path!r} has no PointData array "
                        f"{array_name!r} for output {key!r}",
                    )
                    continue
                if field.association != "PointData":
                    bag.error(
                        "map.output.association",
                        f"block {block.block_id!r} array {array_name!r} is not PointData",
                    )
                    continue
                entries = mapping.block_points.get(block.block_id, ())
                if len(field.values) != len(entries):
                    bag.error(
                        "map.output.tuples",
                        f"block {block.block_id!r} array {array_name!r} has "
                        f"{len(field.values)} tuples but the block has {len(entries)} points",
                    )
                    continue
                for entry, raw in zip(entries, field.values, strict=True):
                    if not entry.framework_id:
                        continue
                    if max(source_indices) >= len(raw):
                        bag.error("map.output.components", f"short result tuple for {key!r}")
                        break
                    recovered = tuple(raw[i] for i in source_indices)
                    if not all(math.isfinite(value) for value in recovered):
                        bag.error("map.output.nonfinite", f"non-finite result for {key!r}")
                        break
                    values.setdefault(entry.framework_id, []).append((recovered, block.block_id))

        missing = sorted(expected_nodes - set(values))
        if missing:
            bag.error(
                "map.output.coverage",
                f"output {key!r} is missing values for {len(missing)} source nodes",
            )

        collected: dict[str, MappedValue] = {}
        conflicts = 0
        for framework_id, candidates in values.items():
            by_block = {block: value for value, block in candidates}
            if len(by_block) != len(candidates):
                bag.error("map.point.duplicate", f"repeated node {framework_id!r} in a block")
                continue
            merged = candidates[0][0]
            if any(not _values_close(merged, value) for value, _ in candidates[1:]):
                conflicts += 1
                merged = None
            collected[framework_id] = MappedValue(
                value=merged,
                blocks=tuple(by_block),
                block_values=by_block if len(by_block) > 1 else {},
            )
        if conflicts:
            report = bag.error if key == "U" else bag.warning
            report(
                "map.output.discontinuous",
                f"output {key!r} has distinct block values at {conflicts} nodes. "
                "The field cannot be published on a shared mesh.",
            )
        fields[key] = MappedField(
            key=key,
            association=association,
            components=components,
            values=collected,
            grouping=grouping,
            recovery=recovery,
        )

    result = MappedResult(
        fields=fields,
        node_count=len({entry.framework_id for entry in node_entries}),
        cell_count=len(cell_entries),
        diagnostics=bag.items,
    )
    return result, bag.items


@dataclass(frozen=True, slots=True)
class _DatasetMap:
    block_points: Mapping[str, tuple[_NodeEntry, ...]]
    expected_nodes: frozenset[str]


def _map_dataset(
    dataset: NormalizedDataset,
    index: _CoordinateIndex,
    cells_by_nodes: Mapping[frozenset[int], list[_CellEntry]],
    catalog: CapabilityCatalog,
    framework_by_tag: Mapping[int, str],
    grouping: str | None,
    bag: DiagnosticBag,
) -> _DatasetMap:
    block_points: dict[str, tuple[_NodeEntry, ...]] = {}
    mapped_cells: set[str] = set()
    block_cells: dict[str, list[_CellEntry]] = {}
    expected_nodes: set[str] = set()
    for block in dataset.blocks:
        if not block.cells:
            continue
        entries: list[_NodeEntry] = []
        for position, point in enumerate(block.points):
            entry = index.match(point)
            if entry is None:
                bag.error(
                    "map.point.unmatched",
                    f"block {block.block_id!r} point {position} at {point} does not map "
                    "to a unique source node",
                )
                entries.append(_NodeEntry(-1, "", point))
                continue
            entries.append(entry)
        block_points[block.block_id] = tuple(entries)
        for cell in block.cells:
            tags = []
            for local in cell.point_indices:
                if local < 0 or local >= len(entries):
                    bag.error(
                        "map.cell.index",
                        f"block {block.block_id!r} cell references out-of-range point {local}",
                    )
                    tags = []
                    break
                tags.append(entries[local].tag)
            if not tags:
                continue
            candidates = cells_by_nodes.get(frozenset(tags), [])
            candidates = [
                candidate
                for candidate in candidates
                if len(tags) == len(candidate.connectivity)
                and cell.vtk_cell_type in catalog.topology(candidate.topology).vtk_cell_types
            ]
            if len(candidates) != 1:
                bag.error(
                    "map.cell.unmatched",
                    f"block {block.block_id!r} cell with {len(tags)} nodes and VTK type "
                    f"{cell.vtk_cell_type} maps to {len(candidates)} source cells",
                )
                continue
            source = candidates[0]
            if source.framework_id in mapped_cells:
                bag.error(
                    "map.cell.duplicate",
                    f"source cell {source.framework_id!r} appears in more than one block",
                )
                continue
            mapped_cells.add(source.framework_id)
            block_cells.setdefault(block.block_id, []).append(source)
            for tag in tags:
                expected_nodes.add(framework_by_tag.get(tag, ""))
    missing_cells = {cell.framework_id for cell in _all_cells(cells_by_nodes)} - mapped_cells
    if missing_cells:
        bag.error(
            "map.cell.coverage",
            f"{len(missing_cells)} source cells were not present in {dataset.path!r}",
        )
    if grouping is not None:
        _validate_grouping(dataset.path, grouping, block_cells, bag)
    return _DatasetMap(
        block_points=block_points,
        expected_nodes=frozenset(node for node in expected_nodes if node),
    )


def _validate_grouping(
    path: str,
    grouping: str,
    block_cells: Mapping[str, Sequence[_CellEntry]],
    bag: DiagnosticBag,
) -> None:
    """Validate that exported blocks preserve the declared grouping policy."""
    populated = {block: cells for block, cells in block_cells.items() if cells}
    if grouping == "shared":
        if len(populated) > 1:
            bag.error(
                "map.grouping.shared",
                f"{path!r} declares shared grouping but contains {len(populated)} blocks "
                "with cells",
            )
        return
    if grouping == "element":
        for block, cells in populated.items():
            if len({cell.framework_id for cell in cells}) > 1:
                bag.error(
                    "map.grouping.element",
                    f"block {block!r} of {path!r} declares element grouping but mixes source cells",
                )
        return
    attribute = (
        "material" if grouping == "material" else "section" if grouping == "section" else None
    )
    if attribute is None:
        bag.error("map.grouping.unknown", f"{path!r} declares unknown grouping {grouping!r}")
        return
    for block, cells in populated.items():
        values = {getattr(cell, attribute) for cell in cells}
        if len(values) > 1:
            bag.error(
                f"map.grouping.{attribute}",
                f"block {block!r} of {path!r} declares {grouping} grouping but mixes "
                f"{attribute} assignments {sorted(str(value) for value in values)}",
            )


def _all_cells(
    cells_by_nodes: Mapping[frozenset[int], list[_CellEntry]],
) -> list[_CellEntry]:
    return [cell for cells in cells_by_nodes.values() for cell in cells]


def _path_matches(path: str, relative: str) -> bool:
    if not relative:
        return True
    normalized = path.replace("\\", "/")
    expected = relative.replace("\\", "/").lstrip("./")
    return normalized == expected or normalized.endswith("/" + expected)


# --------------------------------------------------------------------------------------------------
# manifest helpers


def _node_entries(manifest: Mapping[str, object]) -> tuple[_NodeEntry, ...]:
    entries = []
    for item in _list_of_dicts(manifest.get("nodes")):
        coordinates = _sequence(item["coordinates"])
        entries.append(
            _NodeEntry(
                tag=int(cast(int, item["tag"])),
                framework_id=str(item["framework_id"]),
                coordinates=(
                    float(coordinates[0]),
                    float(coordinates[1]),
                    float(coordinates[2]),
                ),
            )
        )
    return tuple(entries)


def _cell_entries(manifest: Mapping[str, object]) -> tuple[_CellEntry, ...]:
    entries = []
    for item in _list_of_dicts(manifest.get("cells")):
        entries.append(
            _CellEntry(
                tag=int(cast(int, item["tag"])),
                framework_id=str(item["framework_id"]),
                topology=str(item["topology"]),
                connectivity=tuple(int(tag) for tag in _sequence(item["connectivity"])),
                material=None if item.get("material") is None else str(item["material"]),
                section=None if item.get("section") is None else str(item["section"]),
            )
        )
    return tuple(entries)


def _framework_id_of(entries: Sequence[_NodeEntry], tag: int) -> str:
    for entry in entries:
        if entry.tag == tag:
            return entry.framework_id
    return ""


def _coordinate_tolerance(entries: Sequence[_NodeEntry]) -> float:
    if not entries:
        return 1.0e-12
    xs = [entry.coordinates[0] for entry in entries]
    ys = [entry.coordinates[1] for entry in entries]
    zs = [entry.coordinates[2] for entry in entries]
    extent = max(max(xs) - min(xs), max(ys) - min(ys), max(zs) - min(zs))
    # VTK XML default point storage is single precision, so allow a tolerance that covers
    # float32 round-off while remaining far below realistic element spacing.
    return max(extent * 1.0e-6, 1.0e-12)


def _distance(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return math.sqrt((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2 + (a[2] - b[2]) ** 2)


def _list_of_dicts(value: object) -> list[dict[str, object]]:
    if not isinstance(value, list):
        return []
    return [dict(cast(Mapping[str, object], item)) for item in value]


def _sequence(value: object) -> Sequence[object]:
    if isinstance(value, tuple | list):
        return value
    return ()


def _point_field(fields: Mapping[str, FieldArray], name: str) -> FieldArray | None:
    field = fields.get(name)
    if field is not None:
        return field
    # Fall back to the single six-component array when the exporter renamed it.
    candidates = [
        item
        for item in fields.values()
        if item.association == "PointData" and item.component_count == 6
    ]
    return candidates[0] if len(candidates) == 1 else None


# --------------------------------------------------------------------------------------------------
# recovery


def _values_close(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    if len(a) != len(b):
        return False
    return all(
        math.isclose(left, right, rel_tol=1.0e-9, abs_tol=1.0e-12)
        for left, right in zip(a, b, strict=True)
    )
