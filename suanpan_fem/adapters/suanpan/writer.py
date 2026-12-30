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
    manifest = json.loads(json.dumps(compilation.manifest))
    command_line = (executable, "-f", workspace.input_path.name, "-nu")
    manifest.setdefault("solver", {})
    manifest["solver"]["version"] = capabilities.version
    manifest["solver"]["executable"] = executable
    manifest["solver"]["probe_notes"] = list(capabilities.notes)
    manifest["solver"]["command_line"] = list(command_line)
    manifest.setdefault("input", {})
    manifest["input"]["filename"] = workspace.input_path.name
    manifest["input"]["path"] = str(workspace.input_path)
    manifest["run"] = {
        "directory": str(workspace.directory),
        "log": str(workspace.log_path),
        "results": str(workspace.results_directory),
        "command_line": list(command_line),
    }
    manifest["completion"] = {"status": "prepared"}

    entries = (
        (workspace.input_path, compilation.deck),
        *_auxiliary_entries(workspace.directory, compilation),
        (
            workspace.manifest_path,
            json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        ),
    )
    _write_files(entries)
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
    directory = _is_directory_destination(target, as_directory)
    if directory:
        target.mkdir(parents=True, exist_ok=True)
        input_path = target / "model.supan"
        manifest_path = target / "manifest.json"
        manifest = json.loads(json.dumps(compilation.manifest))
        manifest.setdefault("input", {})
        manifest["input"]["filename"] = input_path.name
        manifest["input"]["path"] = str(input_path)
        auxiliary = _auxiliary_entries(target, compilation)
        _write_atomic(
            (
                (input_path, compilation.deck),
                *auxiliary,
                (
                    manifest_path,
                    json.dumps(manifest, indent=2, sort_keys=True) + "\n",
                ),
            )
        )
        return ExportedInput(
            target,
            input_path,
            manifest_path,
            tuple(path for path, _content in auxiliary),
        )

    input_path = target
    input_path.parent.mkdir(parents=True, exist_ok=True)
    auxiliary = _auxiliary_entries(input_path.parent, compilation)
    _write_atomic(((input_path, compilation.deck), *auxiliary))
    return ExportedInput(
        input_path.parent,
        input_path,
        None,
        tuple(path for path, _content in auxiliary),
    )


def _is_directory_destination(target: Path, as_directory: bool | None) -> bool:
    if as_directory is not None:
        return as_directory
    if target.is_dir():
        return True
    return not target.exists() and not target.suffix


def _auxiliary_entries(
    base: Path,
    compilation: CompilationResult,
) -> tuple[tuple[Path, str], ...]:
    return tuple(
        (base / item.relative_path, item.content) for item in compilation.compiled.auxiliary_files
    )


def _write_files(entries: tuple[tuple[Path, str], ...]) -> None:
    for path, text in entries:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="\n")


def _write_atomic(entries: tuple[tuple[Path, str], ...]) -> None:
    """Atomically replace each target file after staging all contents successfully."""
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
    manifest = json.loads(workspace.manifest_path.read_text(encoding="utf-8"))
    for key, value in updates.items():
        manifest[key] = value
    workspace.manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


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
    manifest = json.loads(workspace.manifest_path.read_text(encoding="utf-8"))
    manifest.setdefault("artifacts", {})
    manifest["artifacts"]["inventory"] = inventory_files
    manifest["artifacts"]["blocks"] = blocks or []
    manifest["artifacts"]["unclaimed"] = unclaimed or []
    manifest["completion"] = {
        "status": status,
        "exit_code": exit_code,
    }
    workspace.manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
