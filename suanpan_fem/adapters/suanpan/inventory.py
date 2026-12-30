"""Result artifact discovery and VTM reference resolution."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from ...framework.execution.protocol import BlockReference, OutputInventory, RunWorkspace
from ...framework.model import CompilationResult

__all__ = ["block_references", "collect_outputs", "referenced_datasets"]


def block_references(path: Path) -> tuple[BlockReference, ...]:
    """Return every named multiblock entry and its referenced leaf dataset."""
    root = _parse_vtm(path)
    if root is None:
        return ()
    artifact = path.resolve()
    references: list[BlockReference] = []

    def walk(element: ET.Element, inherited: str) -> None:
        for child in element:
            if child.tag == "Block":
                name = child.get("name") or inherited
                walk(child, name)
            elif child.tag == "DataSet":
                reference = child.get("file")
                dataset = (path.parent / reference).resolve() if reference else None
                references.append(BlockReference(artifact, child.get("name") or inherited, dataset))
            else:
                walk(child, inherited)

    walk(root, "")
    return tuple(references)


def referenced_datasets(path: Path) -> tuple[Path, ...]:
    """Return every dataset referenced by a VTK XML file, recursively."""
    base = path.parent.resolve()
    found: list[Path] = []
    seen: set[Path] = set()
    pending = [path.resolve()]
    while pending:
        candidate = pending.pop()
        if candidate in seen:
            continue
        seen.add(candidate)
        if candidate != path.resolve():
            found.append(candidate)
        if not candidate.is_relative_to(base):
            continue
        root = _parse_vtm(candidate)
        if root is None:
            continue
        for element in reversed(list(root.iter())):
            reference = element.get("file")
            if reference:
                child = (candidate.parent / reference).resolve()
                if child not in seen:
                    pending.append(child)
    return tuple(found)


def _parse_vtm(path: Path) -> ET.Element | None:
    if path.suffix.lower() != ".vtm" or not path.is_file():
        return None
    try:
        return ET.parse(path).getroot()
    except ET.ParseError:
        return None


def collect_outputs(
    workspace: RunWorkspace,
    compilation: CompilationResult,
    exit_code: int | None,
) -> OutputInventory:
    """Inventory expected artifacts, referenced leaves, and unclaimed files."""
    root = workspace.directory.resolve()
    artifacts: list[Path] = []
    missing: list[Path] = []
    leaves: list[Path] = []
    blocks: list[BlockReference] = []
    expected_paths = [output.relative_path for output in compilation.compiled.outputs]
    modal = compilation.compiled.modal
    if modal is not None:
        expected_paths.append(modal.relative_path)
    for relative_path in expected_paths:
        candidate = (workspace.directory / relative_path).resolve()
        if candidate.is_relative_to(root) and candidate.is_file():
            artifacts.append(candidate)
            blocks.extend(block_references(candidate))
            for leaf in referenced_datasets(candidate):
                if not _within(leaf, root) or not leaf.is_file():
                    if leaf not in missing:
                        missing.append(leaf)
                elif leaf not in leaves:
                    leaves.append(leaf)
        else:
            missing.append(candidate)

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


def _within(path: Path, root: Path) -> bool:
    try:
        path.relative_to(root)
    except ValueError:
        return False
    return True
