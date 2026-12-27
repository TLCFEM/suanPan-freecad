"""Result artifact discovery and VTM reference resolution."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

from ...framework.execution.protocol import OutputInventory, RunWorkspace
from ...framework.model import CompilationResult

__all__ = ["collect_outputs", "referenced_datasets"]


def referenced_datasets(path: Path) -> tuple[Path, ...]:
    """Return every dataset referenced by a VTK XML file, recursively."""
    if path.suffix.lower() != ".vtm" or not path.is_file():
        return ()
    try:
        root = ET.parse(path).getroot()
    except ET.ParseError:
        return ()
    found: list[Path] = []
    seen: set[Path] = set()
    for element in root.iter():
        reference = element.get("file")
        if not reference:
            continue
        candidate = (path.parent / reference).resolve()
        if candidate in seen:
            continue
        seen.add(candidate)
        found.append(candidate)
        found.extend(referenced_datasets(candidate))
    return tuple(found)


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
    for output in compilation.compiled.outputs:
        candidate = (workspace.directory / output.relative_path).resolve()
        if candidate.is_file():
            artifacts.append(candidate)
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
