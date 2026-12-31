"""Lazy VTK XML readers producing normalized dataset records."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Sequence
from pathlib import Path

from ...framework.results.model import NormalizedBlock, NormalizedDataset
from .normalize import normalize_block, normalize_dataset, normalize_field_data

__all__ = ["VtkXmlReader", "read_paths"]


class VtkXmlReader:
    """Read VTM/VTU files through VTK and normalize their unstructured grids."""

    def read_paths(self, paths: Sequence[Path | str]) -> tuple[NormalizedDataset, ...]:
        """Read each path and return one normalized dataset per file."""
        return read_paths(paths)

    def read(self, inventory: object) -> tuple[NormalizedDataset, ...]:
        """Read every top-level artifact in an output inventory."""
        artifacts = getattr(inventory, "artifacts", ())
        return read_paths(tuple(artifacts))


def read_paths(paths: Sequence[Path | str]) -> tuple[NormalizedDataset, ...]:
    """Read VTM and VTU files, resolving multiblock hierarchies."""
    import vtk

    datasets: list[NormalizedDataset] = []
    for raw_path in paths:
        path = Path(raw_path)
        if path.suffix.lower() == ".vtm":
            reader = vtk.vtkXMLMultiBlockDataReader()
        elif path.suffix.lower() == ".vtu":
            reader = vtk.vtkXMLUnstructuredGridReader()
        else:
            raise ValueError(f"unsupported VTK file extension {path.suffix!r}")
        expected = _check_references(path)
        output = _read_xml(reader, path)
        blocks: list[NormalizedBlock] = []
        unsupported: list[str] = []
        _walk(output, "", blocks, unsupported)
        if unsupported:
            raise ValueError(
                f"VTK dataset {path} contains unsupported dataset blocks: {', '.join(unsupported)}"
            )
        if not blocks or len(blocks) != expected or any(not block.cells for block in blocks):
            raise ValueError(f"VTK could not read all {expected} populated grids in {path}")
        datasets.append(
            normalize_dataset(
                str(path),
                tuple(blocks),
                {"unsupported_blocks": unsupported},
                normalize_field_data(output.GetFieldData()),
            )
        )
    return tuple(datasets)


def _read_xml(reader: object, path: Path) -> object:
    errors: list[str] = []
    reader.AddObserver("ErrorEvent", lambda _reader, event: errors.append(event))
    reader.SetFileName(str(path))
    reader.Update()
    if errors or reader.GetErrorCode():
        raise ValueError(f"VTK could not read {path} (error code {reader.GetErrorCode()})")
    return reader.GetOutput()


def _check_references(path: Path) -> int:
    """Reject a multiblock file that points to a missing or external leaf dataset."""
    if path.suffix.lower() != ".vtm":
        return 1
    leaves: list[Path] = []
    _validate_tree(path.resolve(), path.parent.resolve(), set(), leaves)
    if len(leaves) > 1:
        # VTK can reuse the previous grid when a subsequent leaf fails and
        # report success on the composite reader. Check each grid in isolation.
        import vtk

        for leaf in leaves:
            grid = _read_xml(vtk.vtkXMLUnstructuredGridReader(), leaf)
            if not grid.GetNumberOfCells():
                raise ValueError(f"VTK could not read any cells from {leaf}")
    return len(leaves)


def _validate_tree(path: Path, base: Path, seen: set[Path], leaves: list[Path]) -> None:
    if path in seen:
        raise ValueError(f"cyclic or repeated VTK multiblock reference at {path}")
    seen.add(path)
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError as error:
        raise ValueError(f"VTK multiblock dataset {path} is not valid XML: {error}") from error
    for element in root.iter():
        reference = element.get("file")
        if not reference:
            if element.tag == "DataSet":
                raise ValueError(f"VTK dataset entry in {path} has no file")
            continue
        candidate = (path.parent / reference).resolve()
        if not candidate.is_relative_to(base) or not candidate.is_file():
            raise ValueError(
                f"VTK multiblock dataset {path} references a missing or external file: "
                f"{reference!r}"
            )
        if candidate.suffix.lower() == ".vtm":
            _validate_tree(candidate, base, seen, leaves)
        elif candidate.suffix.lower() == ".vtu":
            leaves.append(candidate)
        else:
            raise ValueError(f"VTK dataset {path} contains unsupported dataset blocks: {reference}")


def _walk(
    dataset: object,
    prefix: str,
    blocks: list[NormalizedBlock],
    unsupported: list[str],
) -> None:
    if dataset is None:
        return
    if dataset.IsA("vtkMultiBlockDataSet"):
        for index in range(dataset.GetNumberOfBlocks()):
            child = dataset.GetBlock(index)
            if child is None:
                continue
            name = _block_name(dataset, index)
            block_id = f"{prefix}{index}"
            if child.IsA("vtkMultiBlockDataSet"):
                _walk(child, f"{block_id}/", blocks, unsupported)
            elif child.IsA("vtkUnstructuredGrid"):
                blocks.append(normalize_block(child, block_id, name))
            else:
                unsupported.append(block_id)
        return
    if dataset.IsA("vtkUnstructuredGrid"):
        blocks.append(normalize_block(dataset, prefix or "0", None))
        return
    unsupported.append(prefix or "0")


def _block_name(dataset: object, index: int) -> str | None:
    import vtk

    metadata = dataset.GetMetaData(index)
    if metadata is None:
        return None
    name = metadata.Get(vtk.vtkCompositeDataSet.NAME())
    return str(name) if name else None
