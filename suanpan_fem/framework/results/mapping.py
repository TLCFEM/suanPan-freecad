"""Map normalized VTK datasets onto the source mesh using the run manifest."""

from __future__ import annotations

import math
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from ..diagnostics import Diagnostic, DiagnosticBag
from .model import (
    MappedField,
    MappedResult,
    MappedValue,
    NormalizedDataset,
)

__all__ = ["map_datasets"]

if TYPE_CHECKING:
    from ...catalog.outputs import OutputDefinition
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
    formulation: str | None = None


class _CoordinateIndex:
    def __init__(self, entries: Sequence[_NodeEntry], tolerance: float) -> None:
        self._tolerance = tolerance
        self._buckets: dict[tuple[int, int, int], list[_NodeEntry]] = {}
        self._rounded: dict[tuple[float, float, float], list[_NodeEntry]] = {}
        for entry in entries:
            self._buckets.setdefault(self._key(entry.coordinates), []).append(entry)
            # vtkPoints rounds each coordinate independently to Float32. Far from
            # the origin this can exceed the mesh-relative search radius.
            rounded = struct.unpack("3f", struct.pack("3f", *entry.coordinates))
            if _distance(entry.coordinates, rounded) > tolerance:
                self._rounded.setdefault(rounded, []).append(entry)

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
        matches = {entry.framework_id: entry for entry in self._rounded.get(point, ())}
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
    _validate_mesh(manifest, node_entries, cell_entries, catalog)
    tolerance = _coordinate_tolerance(node_entries)
    index = _CoordinateIndex(node_entries, tolerance)
    cells_by_nodes: dict[tuple[int, ...], list[_CellEntry]] = {}
    for cell in cell_entries:
        topology = catalog.topology(cell.topology)
        ordered = topology.connectivity_to_vtk(cell.connectivity)
        cells_by_nodes.setdefault(ordered, []).append(cell)
    framework_by_tag = {entry.tag: entry.framework_id for entry in node_entries}

    formulations = {cell.formulation for cell in cell_entries if cell.formulation is not None}
    fields: dict[str, MappedField] = {}
    seen: set[str] = set()
    for declaration in _list_of_dicts(manifest.get("outputs")):
        key = str(declaration["key"])
        if key in seen:
            bag.error("map.output.duplicate", f"output {key!r} is declared more than once")
            continue
        seen.add(key)
        output = catalog.outputs.get(key)
        if output is None:
            bag.error("map.output.unknown", f"unknown output {key!r}")
            continue
        unsupported = sorted(
            name
            for name in formulations
            if key not in catalog.formulation(name).traits.output_capabilities
        )
        if unsupported:
            bag.error("map.output.unsupported", f"{key!r} unsupported by {unsupported}")
            continue
        if output.analysis_kinds:
            analysis = manifest.get("analysis")
            if (
                not isinstance(analysis, Mapping)
                or analysis.get("kind") not in output.analysis_kinds
            ):
                bag.error("map.output.unsupported", f"{key!r} incompatible with analysis kind")
                continue
        if output.material_laws:
            laws = {str(item.get("law")) for item in _list_of_dicts(manifest.get("materials"))}
            if not laws or not laws.issubset(output.material_laws):
                bag.error(
                    "map.output.unsupported",
                    f"{key!r} incompatible with material laws {sorted(laws)}",
                )
                continue
        try:
            output = catalog.output(key, formulations)
        except ValueError as error:
            bag.error("map.output.unsupported", str(error))
            continue
        contract = output.result_contract()
        if output.component_units and (
            declaration.get("component_units") != contract["component_units"]
            or declaration.get("grouping") != output.grouping
        ):
            bag.error(
                "map.output.contract",
                f"invalid local units or grouping for {key!r}, rerun the analysis",
            )
            continue
        indices = declaration.get("source_component_indices")
        if (
            indices != contract["source_component_indices"]
            or any(type(i) is not int for i in indices)
            or declaration.get("components") != contract["components"]
        ):
            bag.error("map.output.components", f"invalid component selection for {key!r}")
            continue
        required = {"association", "vtk_array_name", "recovery"}
        mismatches = [
            name
            for name, value in contract.items()
            if (name in required or name in declaration) and declaration.get(name) != value
        ]
        if mismatches:
            bag.error(
                "map.output.contract",
                f"output {key!r} conflicts with the catalog in {', '.join(mismatches)}",
            )
            continue
        grouping = str(declaration["grouping"])
        relative_path = str(declaration["relative_path"])
        if output.association != "PointData":
            bag.error(
                "map.output.association",
                f"output {key!r} declares unsupported association {output.association!r}",
            )
            continue
        matching = [dataset for dataset in datasets if _path_matches(dataset.path, relative_path)]
        if len(matching) != 1:
            bag.error(
                "map.output.dataset",
                f"output {key!r} expects one dataset at {relative_path!r}, found {len(matching)}",
            )
            continue
        dataset = matching[0]
        mapping = _map_dataset(
            dataset, index, cells_by_nodes, catalog, framework_by_tag, grouping, bag
        )
        fields[key] = _map_field(dataset, mapping, output, grouping, bag)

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
    block_elements: Mapping[str, str]


def _map_field(
    dataset: NormalizedDataset,
    mapping: _DatasetMap,
    output: OutputDefinition,
    grouping: str,
    bag: DiagnosticBag,
) -> MappedField:
    """Recover catalog components and retain each contributing block at interfaces."""
    key = output.key
    array_name = output.vtk_array_name
    source_indices = output.source_component_indices
    values: dict[str, list[tuple[tuple[float, ...], str]]] = {}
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
        if field.component_count != output.storage_components:
            bag.error("map.output.components", f"unexpected storage width for {key!r}")
            continue
        entries = mapping.block_points.get(block.block_id, ())
        if len(field.values) != len(entries):
            bag.error(
                "map.output.tuples",
                f"block {block.block_id!r} array {array_name!r} has "
                f"{len(field.values)} tuples but the block has {len(entries)} points",
            )
            continue
        source = mapping.block_elements.get(block.block_id, block.block_id)
        for entry, raw in zip(entries, field.values, strict=True):
            if not entry.framework_id:
                continue
            if len(raw) != output.storage_components:
                bag.error("map.output.components", f"invalid tuple width for {key!r}")
                break
            recovered = tuple(raw[i] for i in source_indices)
            if not all(math.isfinite(value) for value in recovered):
                bag.error("map.output.nonfinite", f"non-finite result for {key!r}")
                break
            values.setdefault(entry.framework_id, []).append((recovered, source))
    missing = mapping.expected_nodes - values.keys()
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
            if grouping != "element":
                conflicts += 1
            merged = None
        collected[framework_id] = MappedValue(
            value=merged,
            blocks=tuple(by_block),
            block_values=by_block if grouping == "element" or len(by_block) > 1 else {},
        )
    if conflicts:
        report = bag.error if output.requires_continuity else bag.warning
        report(
            "map.output.discontinuous",
            f"output {key!r} has distinct block values at {conflicts} nodes. "
            "The field cannot be published on a shared mesh.",
        )
    return MappedField(
        key=key,
        association=output.association,
        components=output.components,
        values=collected,
        grouping=grouping,
        recovery=output.recovery,
    )


def _map_dataset(
    dataset: NormalizedDataset,
    index: _CoordinateIndex,
    cells_by_nodes: Mapping[tuple[int, ...], list[_CellEntry]],
    catalog: CapabilityCatalog,
    framework_by_tag: Mapping[int, str],
    grouping: str,
    bag: DiagnosticBag,
) -> _DatasetMap:
    block_points: dict[str, tuple[_NodeEntry, ...]] = {}
    mapped_cells: set[str] = set()
    block_cells: dict[str, list[_CellEntry]] = {}
    expected_nodes: set[str] = set()
    for block in dataset.blocks:
        if not block.cells:
            continue
        if block.block_id in block_points:
            bag.error("map.block.duplicate", f"duplicate block identifier {block.block_id!r}")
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
            candidates = cells_by_nodes.get(tuple(tags), [])
            candidates = [
                candidate
                for candidate in candidates
                if cell.vtk_cell_type in catalog.topology(candidate.topology).vtk_cell_types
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
            if grouping == "element" and len(entries) != len(source.connectivity):
                bag.error("map.grouping.element", f"unexpected points in block {block.block_id!r}")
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
    _validate_grouping(dataset.path, grouping, block_cells, bag)
    return _DatasetMap(
        block_points=block_points,
        block_elements={block: cells[0].framework_id for block, cells in block_cells.items()}
        if grouping == "element"
        else {},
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
    if grouping not in {"material", "section"}:
        bag.error("map.grouping.unknown", f"{path!r} declares unknown grouping {grouping!r}")
        return
    owners: dict[str, str] = {}
    for block, cells in populated.items():
        values = {getattr(cell, grouping) for cell in cells}
        if len(values) == 1 and None not in values:
            assignment = next(iter(values))
            if assignment in owners:
                bag.error(
                    f"map.grouping.{grouping}",
                    f"{grouping} {assignment!r} split across blocks "
                    f"{owners[assignment]!r} and {block!r} of {path!r}",
                )
            owners[assignment] = block
        else:
            bag.error(
                f"map.grouping.{grouping}",
                f"block {block!r} of {path!r} declares {grouping} grouping but mixes "
                f"{grouping} assignments {sorted(str(value) for value in values)}",
            )


def _all_cells(
    cells_by_nodes: Mapping[tuple[int, ...], list[_CellEntry]],
) -> list[_CellEntry]:
    return [cell for cells in cells_by_nodes.values() for cell in cells]


def _path_matches(path: str, relative: str) -> bool:
    if not relative:
        return False
    normalized = path.replace("\\", "/")
    expected = relative.replace("\\", "/").removeprefix("./")
    return normalized == expected or normalized.endswith("/" + expected)


# --------------------------------------------------------------------------------------------------
# manifest helpers


def _validate_mesh(
    manifest: Mapping[str, object],
    nodes: Sequence[_NodeEntry],
    cells: Sequence[_CellEntry],
    catalog: CapabilityCatalog,
) -> None:
    for kind, entries in (("node", nodes), ("cell", cells)):
        if not entries or len({item.tag for item in entries}) != len(entries):
            raise ValueError(f"missing or duplicate {kind} tags")
        if len({item.framework_id for item in entries}) != len(entries):
            raise ValueError(f"duplicate {kind} identities")
    tags = {node.tag for node in nodes}
    for cell in cells:
        topology = catalog.topology(cell.topology)
        if (
            len(cell.connectivity) != topology.node_count
            or len(set(cell.connectivity)) != topology.node_count
            or not tags.issuperset(cell.connectivity)
        ):
            raise ValueError(f"invalid connectivity for source cell {cell.framework_id!r}")
        if cell.formulation is None and (
            "manifest_schema_version" in manifest or topology.domain_dimension == 1
        ):
            raise ValueError(f"missing formulation for source cell {cell.framework_id!r}")
        if cell.formulation is not None:
            traits = catalog.formulations[cell.formulation].traits
            if traits.topology_key != cell.topology:
                raise ValueError(f"formulation does not match topology of {cell.framework_id!r}")

    if "vtk" in manifest or "manifest_schema_version" in manifest:
        vtk = manifest.get("vtk")
        if not isinstance(vtk, Mapping) or (
            vtk.get("geometry") != "undeformed"
            or type(vtk.get("geometry_scale")) not in (int, float)
            or vtk.get("geometry_scale") != 0
            or vtk.get("coordinates") != "m"
            or vtk.get("connectivity") != "vtk-standard"
            or vtk.get("array_association") != "PointData"
            or vtk.get("cell_types")
            != {
                key: list(catalog.topology(key).vtk_cell_types)
                for key in {cell.topology for cell in cells}
            }
        ):
            raise ValueError("expected undeformed standard VTK geometry in metres at zero scale")


def _tag(value: object) -> int:
    if type(value) is not int or value <= 0:
        raise ValueError(f"invalid solver tag {value!r}")
    return value


def _node_entries(manifest: Mapping[str, object]) -> tuple[_NodeEntry, ...]:
    entries = []
    for item in _list_of_dicts(manifest.get("nodes")):
        coordinates = _sequence(item["coordinates"])
        if len(coordinates) != 3 or any(
            type(value) not in (int, float) or not math.isfinite(value) for value in coordinates
        ):
            raise ValueError("expected three finite source coordinates")
        entries.append(
            _NodeEntry(
                tag=_tag(item["tag"]),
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
                tag=_tag(item["tag"]),
                framework_id=str(item["framework_id"]),
                topology=str(item["topology"]),
                connectivity=tuple(_tag(tag) for tag in _sequence(item["connectivity"])),
                formulation=None if "formulation" not in item else str(item["formulation"]),
                material=None if item.get("material") is None else str(item["material"]),
                section=None if item.get("section") is None else str(item["section"]),
            )
        )
    return tuple(entries)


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


def _values_close(a: tuple[float, ...], b: tuple[float, ...]) -> bool:
    if len(a) != len(b):
        return False
    return all(
        math.isclose(left, right, rel_tol=1.0e-9, abs_tol=1.0e-12)
        for left, right in zip(a, b, strict=True)
    )
