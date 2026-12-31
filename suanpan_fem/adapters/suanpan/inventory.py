"""Result artifact discovery and VTM reference resolution."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from collections.abc import Iterator
from pathlib import Path

from ...framework.execution.protocol import BlockReference, OutputInventory, RunWorkspace
from ...framework.model import CompilationResult

__all__ = ["block_references", "collect_outputs", "referenced_datasets"]


def _read_vtm(path: Path) -> tuple[tuple[BlockReference, ...], list[Path]]:
    """Read block metadata and direct file links together, in document order."""
    if path.suffix.lower() != ".vtm" or not path.is_file():
        return (), []
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        # Inventory is best effort. The VTK reader diagnoses invalid XML before import.
        return (), []

    blocks: list[BlockReference] = []
    links: list[Path] = []
    pending = [(root, "")]
    while pending:
        element, inherited = pending.pop()
        name = element.get("name") or inherited
        reference = element.get("file")
        dataset = None
        if reference:
            dataset = (path.parent / reference).resolve()
            links.append(dataset)
        if element.tag == "DataSet":
            blocks.append(BlockReference(path, name, dataset))
        if element.tag == "Block":
            inherited = name
        pending.extend((child, inherited) for child in reversed(element))
    return tuple(blocks), links


def block_references(path: Path) -> tuple[BlockReference, ...]:
    """Return every named multiblock entry and its referenced leaf dataset."""
    blocks, _ = _read_vtm(path.resolve())
    return blocks


def _walk_links(path: Path, links: list[Path]) -> Iterator[Path]:
    """Visit descendants once without following links outside the artifact directory."""
    seen = {path}
    pending = list(reversed(links))
    while pending:
        candidate = pending.pop()
        if candidate in seen:
            continue
        seen.add(candidate)
        yield candidate
        if candidate.is_relative_to(path.parent) and candidate.suffix.lower() == ".vtm":
            _, children = _read_vtm(candidate)
            pending.extend(reversed(children))


def referenced_datasets(path: Path) -> tuple[Path, ...]:
    """Return every dataset referenced by a VTK XML file, recursively."""
    path = path.resolve()
    _, links = _read_vtm(path)
    return tuple(_walk_links(path, links))


def collect_outputs(
    workspace: RunWorkspace,
    compilation: CompilationResult,
    exit_code: int | None,
) -> OutputInventory:
    """Inventory expected artifacts, referenced leaves, and unclaimed files."""
    root = workspace.directory.resolve()
    artifacts: list[Path] = []
    missing: dict[Path, None] = {}
    leaves: dict[Path, None] = {}
    blocks: list[BlockReference] = []
    expected_paths = [output.relative_path for output in compilation.compiled.outputs]
    modal = compilation.compiled.modal
    if modal is not None:
        expected_paths.append(modal.relative_path)
    for relative_path in expected_paths:
        candidate = (workspace.directory / relative_path).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            artifacts.append(candidate)
            references, links = _read_vtm(candidate)
            blocks.extend(references)
            for leaf in _walk_links(candidate, links):
                if not leaf.is_relative_to(candidate.parent) or not leaf.is_file():
                    missing[leaf] = None
                else:
                    leaves[leaf] = None
        else:
            missing[candidate] = None

    claimed = set(artifacts) | set(leaves)
    unclaimed: list[Path] = []
    if workspace.results_directory.is_dir():
        for item in sorted(workspace.results_directory.rglob("*")):
            resolved = item.resolve()
            if item.is_file() and resolved not in claimed:
                unclaimed.append(resolved)

    return OutputInventory(
        root=root,
        artifacts=tuple(artifacts),
        leaf_files=tuple(leaves),
        blocks=tuple(blocks),
        unclaimed=tuple(unclaimed),
        missing=tuple(missing),
        log_path=workspace.log_path if workspace.log_path.is_file() else None,
        exit_code=exit_code,
    )
