"""Write compiled runs into a run workspace or an exported destination."""

from __future__ import annotations

import contextlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from ...framework.execution.protocol import (
    BackendCapabilities,
    PreparedRun,
    RunWorkspace,
    read_manifest,
)
from ...framework.model import CompilationResult

__all__ = ["ExportedInput", "write_exported_input", "write_prepared_run"]


@dataclass(frozen=True, slots=True)
class ExportedInput:
    """Files written by :func:`write_exported_input`."""

    destination: Path
    input_path: Path
    manifest_path: Path | None = None
    auxiliary_paths: tuple[Path, ...] = ()


def write_prepared_run(
    workspace: RunWorkspace,
    compilation: CompilationResult,
    executable: str,
    capabilities: BackendCapabilities,
) -> PreparedRun:
    """Write the canonical deck and updated manifest, returning a prepared run."""
    manifest = _input_manifest(compilation, workspace.input_path)
    command_line = (executable, "-f", workspace.input_path.name, "-nu")
    manifest["solver"] = {
        **manifest.get("solver", {}),
        "version": capabilities.version,
        "executable": executable,
        "probe_notes": list(capabilities.notes),
        "command_line": list(command_line),
    }
    manifest["run"] = {
        "directory": str(workspace.directory),
        "log": str(workspace.log_path),
        "results": str(workspace.results_directory),
        "command_line": list(command_line),
    }
    manifest["completion"] = {"status": "prepared"}

    _write_input(compilation, workspace.input_path, workspace.manifest_path, manifest)
    return PreparedRun(
        workspace=workspace,
        compilation=compilation,
        command_line=command_line,
    )


def write_exported_input(
    compilation: CompilationResult,
    destination: str | Path,
    *,
    as_directory: bool | None = None,
) -> ExportedInput:
    """Write a compiled input deck to *destination* without running the solver.

    A directory destination receives ``model.supan`` and ``manifest.json``. A file destination
    receives only the deck. When *as_directory* is omitted, an existing directory, or a
    non-existing path without a suffix, is treated as a directory destination; every other path
    is treated as an explicit file.
    """
    target = Path(destination).expanduser()
    if _is_directory_destination(target, as_directory):
        workspace = RunWorkspace.at(target)
        input_path = workspace.input_path
        manifest_path = workspace.manifest_path
        manifest = _input_manifest(compilation, input_path)
    else:
        input_path, manifest_path, manifest = target, None, None
    auxiliary = _write_input(compilation, input_path, manifest_path, manifest)
    return ExportedInput(input_path.parent, input_path, manifest_path, auxiliary)


def _input_manifest(compilation: CompilationResult, path: Path) -> dict[str, object]:
    manifest = dict(compilation.manifest)
    manifest["input"] = {
        **manifest.get("input", {}),
        "filename": path.name,
        "path": str(path),
    }
    return manifest


def _write_input(
    compilation: CompilationResult,
    input_path: Path,
    manifest_path: Path | None,
    manifest: dict[str, object] | None,
) -> tuple[Path, ...]:
    auxiliary = _auxiliary_entries(input_path.parent, compilation)
    entries = [(input_path, compilation.deck), *auxiliary]
    if manifest_path is not None and manifest is not None:
        entries.append((manifest_path, _serialize(manifest)))
    _write_atomic(tuple(entries))
    return tuple(path for path, _ in auxiliary)


def _is_directory_destination(target: Path, as_directory: bool | None) -> bool:
    if as_directory is not None:
        return as_directory
    if target.is_dir():
        return True
    return not target.exists() and not target.suffix


def _serialize(manifest: dict[str, object]) -> str:
    return json.dumps(manifest, indent=2, sort_keys=True, allow_nan=False) + "\n"


def _auxiliary_entries(
    base: Path,
    compilation: CompilationResult,
) -> tuple[tuple[Path, str], ...]:
    entries = []
    root = base.resolve()
    for item in compilation.compiled.auxiliary_files:
        path = base / item.relative_path
        if Path(item.relative_path).is_absolute() or not path.resolve().is_relative_to(root):
            raise ValueError(f"auxiliary path outside destination: {item.relative_path!r}")
        entries.append((path, item.content))
    return tuple(entries)


def _write_atomic(entries: tuple[tuple[Path, str], ...]) -> None:
    """Atomically replace each target file after staging all contents successfully."""
    if len({path.resolve() for path, _ in entries}) != len(entries):
        raise ValueError("multiple inputs target the same file")
    staged: list[tuple[Path, Path]] = []
    try:
        for path, text in entries:
            path.parent.mkdir(parents=True, exist_ok=True)
            handle, temporary = tempfile.mkstemp(
                prefix=f".{path.name}.",
                suffix=".tmp",
                dir=path.parent,
            )
            temporary_path = Path(temporary)
            staged.append((temporary_path, path))
            with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
                stream.write(text)
        for temporary_path, path in staged:
            os.replace(temporary_path, path)
    finally:
        for temporary_path, _path in staged:
            with contextlib.suppress(FileNotFoundError):
                temporary_path.unlink()


def update_manifest(workspace: RunWorkspace, **updates: object) -> None:
    """Merge *updates* into the persisted manifest."""
    manifest = read_manifest(workspace.manifest_path)
    manifest.update(updates)
    _write_atomic(((workspace.manifest_path, _serialize(manifest)),))


def mark_inventory(
    workspace: RunWorkspace,
    inventory_files: list[str],
    *,
    exit_code: int | None,
    status: str,
    blocks: list[dict[str, object]] | None = None,
    unclaimed: list[str] | None = None,
) -> None:
    """Record the collected artifact inventory and completion status."""
    manifest = read_manifest(workspace.manifest_path)
    artifacts = manifest.setdefault("artifacts", {})
    if not isinstance(artifacts, dict):
        raise ValueError("manifest artifacts must be an object")
    artifacts.update(inventory=inventory_files, blocks=blocks or [], unclaimed=unclaimed or [])
    manifest["completion"] = {"status": status, "exit_code": exit_code}
    _write_atomic(((workspace.manifest_path, _serialize(manifest)),))
