"""Write compiled runs into a run workspace."""

from __future__ import annotations

import json

from ...framework.execution.protocol import (
    BackendCapabilities,
    PreparedRun,
    RunWorkspace,
)
from ...framework.model import CompilationResult

__all__ = ["write_prepared_run"]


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

    workspace.input_path.write_text(compilation.deck, encoding="utf-8", newline="\n")
    workspace.manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )
    return PreparedRun(
        workspace=workspace,
        compilation=compilation,
        command_line=command_line,
    )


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
