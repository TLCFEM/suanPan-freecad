"""Lazy VTK XML readers producing normalized dataset records."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

from ...framework.results.model import NormalizedBlock, NormalizedDataset
from .normalize import normalize_block, normalize_dataset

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
        reader.SetFileName(str(path))
        reader.Update()
        output = reader.GetOutput()
        blocks: list[NormalizedBlock] = []
        unsupported: list[str] = []
        _walk(output, "", blocks, unsupported)
        datasets.append(
            normalize_dataset(
                str(path),
                tuple(blocks),
                {"unsupported_blocks": unsupported},
            )
        )
    return tuple(datasets)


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
