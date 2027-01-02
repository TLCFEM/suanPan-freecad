"""Application-service finalisation diagnostics."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from suanpan_fem.application.service import ActiveRun, AnalysisService
from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.framework.compiler import compile_snapshot
from suanpan_fem.framework.execution.protocol import (
    OutputInventory,
    PreparedRun,
    RunCallbacks,
    RunHandle,
    RunState,
    RunWorkspace,
)

from .factories import hexa8_snapshot


class _Backend:
    def __init__(self, inventory: OutputInventory) -> None:
        self.inventory = inventory

    def wait(self, handle: RunHandle) -> int:
        handle.exit_code = 0
        return 0

    def finish(self, handle, state):
        self.terminal_state = state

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


@pytest.mark.parametrize(
    ("stage", "expected"),
    [
        ("reader", "run.reader"),
        ("mapping", "run.mapping"),
        ("corrupt", "run.manifest"),
        ("modified", "run.manifest"),
        ("schema", "run.manifest"),
        ("artifacts", "run.manifest"),
        ("output", "run.output"),
        ("collection", "run.inventory"),
        ("exit", "run.exit"),
        ("cancel", "run.cancelled"),
        ("modal", "run.modal.reader"),
    ],
)
def test_failure_finishes_callback_sequence(tmp_path, stage, expected):
    workspace = RunWorkspace.create(tmp_path, stage)
    compilation = compile_snapshot(hexa8_snapshot(), CATALOG)
    manifest = dict(compilation.manifest)
    if stage == "modal":
        manifest["analysis"] = {"kind": "eigen"}
    if stage == "mapping":
        manifest["outputs"] = [{}]
    compilation = replace(compilation, manifest=dict(manifest))
    if stage == "modified":
        manifest["outputs"] = []
    elif stage == "schema":
        manifest["manifest_schema_version"] = True
    elif stage == "artifacts":
        manifest["artifacts"] = {"expected": ["other.vtm"]}
    workspace.manifest_path.write_text("{" if stage == "corrupt" else json.dumps(manifest))

    class Backend(_Backend):
        def wait(self, handle):
            return 7 if stage == "exit" else 0

        def collect_outputs(self, handle):
            if stage == "collection":
                raise OSError("disk full")
            return self.inventory

    class Reader(_Reader):
        def read(self, inventory):
            if stage == "reader":
                return super().read(inventory)
            return ()

    states = []
    active = replace(
        _active(workspace, compilation), callbacks=RunCallbacks(on_state=states.append)
    )
    active.handle.cancelled = stage == "cancel"
    if stage == "output":
        active.handle.output_error = "disk full"
    service = AnalysisService(CATALOG, Backend(_inventory(workspace)), Reader())
    outcome = service.complete(active)
    assert not outcome.succeeded
    assert expected in {item.code for item in outcome.diagnostics}
    terminal = RunState.CANCELLED if stage == "cancel" else RunState.FAILED
    assert service.backend.terminal_state == terminal
    assert states[-1] == terminal
    assert states.count(terminal) == 1
    assert RunState.COMPLETED not in states
