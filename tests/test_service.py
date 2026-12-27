"""Application-service finalisation diagnostics."""

from __future__ import annotations

import json
from pathlib import Path

from suanpan_fem.application.service import ActiveRun, AnalysisService
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.framework.compiler import compile_snapshot
from suanpan_fem.framework.execution.protocol import (
    OutputInventory,
    PreparedRun,
    RunHandle,
    RunWorkspace,
)

from .factories import hexa8_snapshot


class _Backend:
    def __init__(self, inventory: OutputInventory) -> None:
        self.inventory = inventory

    def wait(self, handle: RunHandle) -> int:
        handle.exit_code = 0
        return 0

    def collect_outputs(self, handle: RunHandle) -> OutputInventory:
        return self.inventory


class _Reader:
    def read(self, inventory: OutputInventory) -> tuple[()]:
        raise RuntimeError("stop after the inventory checks")


def _active(workspace: RunWorkspace, compilation: object) -> ActiveRun:
    prepared = PreparedRun(
        workspace=workspace,
        compilation=compilation,  # type: ignore[arg-type]
        command_line=("suanpan",),
    )
    return ActiveRun(prepared=prepared, handle=RunHandle(workspace, ("suanpan",)))


def _inventory(workspace: RunWorkspace) -> OutputInventory:
    return OutputInventory(
        root=workspace.directory.resolve(),
        artifacts=(workspace.results_directory / "U.vtm",),
        unclaimed=(workspace.results_directory / "extra.txt",),
        exit_code=0,
    )


def test_unclaimed_artifacts_are_reported(tmp_path: Path) -> None:
    workspace = RunWorkspace.create(tmp_path, "unclaimed")
    compilation = compile_snapshot(hexa8_snapshot(), CATALOG)
    service = AnalysisService(CATALOG, _Backend(_inventory(workspace)), _Reader())
    outcome = service.complete(_active(workspace, compilation))
    codes = {item.code for item in outcome.diagnostics}
    assert "run.unclaimed" in codes
    assert not outcome.succeeded


def test_solver_probe_notes_are_reported(tmp_path: Path) -> None:
    workspace = RunWorkspace.create(tmp_path, "probe")
    compilation = compile_snapshot(hexa8_snapshot(), CATALOG)
    manifest = dict(compilation.manifest)
    manifest["solver"] = {"probe_notes": ["suanPan 0.0.1 is not tested"]}
    workspace.manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
    service = AnalysisService(CATALOG, _Backend(_inventory(workspace)), _Reader())
    outcome = service.complete(_active(workspace, compilation))
    notes = [item for item in outcome.diagnostics if item.code == "run.solver.probe"]
    assert [item.message for item in notes] == ["suanPan 0.0.1 is not tested"]
