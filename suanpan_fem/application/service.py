"""Use-case orchestration for compiling, executing, importing, and publishing runs."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

from ..framework.compiler import compile_snapshot
from ..framework.diagnostics import Diagnostic, DiagnosticBag, has_errors
from ..framework.execution.protocol import (
    DatasetReader,
    ModalReader,
    OutputInventory,
    PreparedRun,
    RunCallbacks,
    RunHandle,
    RunState,
    RunWorkspace,
    SolverBackend,
)
from ..framework.model import CompilationResult, DocumentSnapshot
from ..framework.results.model import MappedResult, ModalResult, RecoveredResult
from .importing import import_results, read_result_manifest
from .status import scan_log

__all__ = ["ActiveRun", "AnalysisService", "RunOutcome"]

if TYPE_CHECKING:
    from ..catalog.registry import CapabilityCatalog


@dataclass(frozen=True, slots=True)
class ActiveRun:
    """A prepared run whose solver process has been started."""

    prepared: PreparedRun
    handle: RunHandle
    callbacks: RunCallbacks = field(default_factory=RunCallbacks)

    @property
    def workspace(self) -> RunWorkspace:
        """Return the active run workspace."""
        return self.prepared.workspace

    @property
    def process(self) -> object | None:
        """Return the underlying process object when available."""
        return self.handle.process


@dataclass(frozen=True, slots=True)
class RunOutcome:
    """Result of one orchestrated run, successful or not."""

    compilation: CompilationResult
    inventory: OutputInventory
    mapped: MappedResult | None
    recovered: RecoveredResult | None
    modal: ModalResult | None = None
    diagnostics: tuple[Diagnostic, ...] = ()
    published: object | None = None
    analysis_time: float | None = None
    extra: Mapping[str, object] = field(default_factory=dict)

    @property
    def succeeded(self) -> bool:
        """Return whether every stage completed without an error diagnostic."""
        return not has_errors(self.diagnostics)


class AnalysisService:
    """Coordinate the backend, reader, mapper, and optional publisher."""

    def __init__(
        self,
        catalog: CapabilityCatalog,
        backend: SolverBackend,
        reader: DatasetReader,
        publisher: object | None = None,
        modal_reader: ModalReader | None = None,
    ) -> None:
        self.catalog = catalog
        self.backend = backend
        self.reader = reader
        self.publisher = publisher
        self.modal_reader = modal_reader

    def compile(self, snapshot: DocumentSnapshot) -> CompilationResult:
        """Compile a snapshot without touching the filesystem."""
        return compile_snapshot(snapshot, self.catalog)

    def prepare(
        self,
        snapshot: DocumentSnapshot,
        parent_directory: Path,
        run_id: str,
        compilation: CompilationResult | None = None,
        workspace: RunWorkspace | None = None,
    ) -> PreparedRun:
        """Compile if needed and write a new run workspace."""
        result = compilation or self.compile(snapshot)
        target = workspace or RunWorkspace.create(Path(parent_directory), run_id)
        return self.backend.prepare(result, target)

    def begin(
        self,
        snapshot: DocumentSnapshot,
        parent_directory: Path,
        run_id: str,
        callbacks: RunCallbacks | None = None,
        compilation: CompilationResult | None = None,
        workspace: RunWorkspace | None = None,
    ) -> ActiveRun:
        """Prepare and start a run without waiting for completion."""
        hooks = callbacks or RunCallbacks()
        prepared = self.prepare(snapshot, parent_directory, run_id, compilation, workspace)
        handle = self.backend.start(prepared, hooks)
        return ActiveRun(prepared=prepared, handle=handle, callbacks=hooks)

    def complete(self, active: ActiveRun, callbacks: RunCallbacks | None = None) -> RunOutcome:
        """Wait for an active run, then collect, map, and optionally publish."""
        hooks = callbacks or active.callbacks
        code = self.backend.wait(active.handle)
        compilation = active.prepared.compilation
        try:
            inventory = self.backend.collect_outputs(active.handle)
        except (OSError, ValueError, RecursionError, TypeError) as error:
            bag = DiagnosticBag()
            bag.error("run.inventory", f"could not collect solver artifacts: {error}")
            inventory = OutputInventory(active.workspace.directory, (), exit_code=code)
            outcome = RunOutcome(compilation, inventory, None, None, diagnostics=bag.items)
        else:
            outcome = self._finalize(compilation, active.handle, inventory, hooks, code)
        state = RunState.COMPLETED if outcome.succeeded else RunState.FAILED
        if active.handle.cancelled:
            state = RunState.CANCELLED
        try:
            self.backend.finish(active.handle, state)
        except (OSError, ValueError, RecursionError, TypeError) as error:
            bag = DiagnosticBag(outcome.diagnostics)
            bag.error("run.completion", f"could not persist run completion: {error}")
            outcome = replace(outcome, diagnostics=bag.items)
            if state is RunState.COMPLETED:
                state = RunState.FAILED
        hooks.state(state)
        return outcome

    def run_blocking(
        self,
        snapshot: DocumentSnapshot,
        parent_directory: Path,
        run_id: str,
        callbacks: RunCallbacks | None = None,
    ) -> RunOutcome:
        """Compile, run, import, and optionally publish in one blocking call."""
        active = self.begin(snapshot, parent_directory, run_id, callbacks)
        return self.complete(active, callbacks)

    # ---------------------------------------------------------------------------------------------
    # internals

    def _finalize(
        self,
        compilation: CompilationResult,
        handle: RunHandle,
        inventory: OutputInventory,
        callbacks: RunCallbacks,
        code: int,
    ) -> RunOutcome:
        bag = DiagnosticBag()
        analysis_time = scan_log(inventory.log_path, bag)

        def outcome(
            mapped: MappedResult | None = None,
            recovered: RecoveredResult | None = None,
            published: object | None = None,
            modal: ModalResult | None = None,
        ) -> RunOutcome:
            return RunOutcome(
                compilation=compilation,
                inventory=inventory,
                mapped=mapped,
                recovered=recovered,
                modal=modal,
                diagnostics=bag.items,
                published=published,
                analysis_time=analysis_time,
            )

        if handle.output_error:
            bag.error("run.output", handle.output_error)
        if handle.cancelled:
            bag.error("run.cancelled", "the solver run was cancelled")
        elif code != 0 or inventory.exit_code not in (0, None):
            bag.error(
                "run.exit",
                f"solver exit code {code or inventory.exit_code}; see {inventory.log_path}",
            )
        if inventory.missing:
            names = ", ".join(str(item) for item in inventory.missing)
            bag.error("run.missing", f"expected result artifacts are missing: {names}")
        if not inventory.artifacts:
            bag.error("run.artifacts", "the solver produced no result artifacts")
        if inventory.unclaimed:
            names = ", ".join(
                str(item.relative_to(inventory.root))
                if item.is_relative_to(inventory.root)
                else str(item)
                for item in inventory.unclaimed
            )
            bag.warning(
                "run.unclaimed",
                f"the solver produced result files that are not part of the output contract: "
                f"{names}",
                hint="unexpected artifacts are retained in the run directory for inspection",
            )

        if bag.has_errors():
            return outcome()

        try:
            manifest = read_result_manifest(handle.workspace)
        except (OSError, ValueError, RecursionError) as error:
            bag.error("run.manifest", f"could not read run manifest: {error}")
            return outcome()
        for key in (
            "manifest_schema_version",
            "source_mesh",
            "nodes",
            "cells",
            "outputs",
            "vtk",
            "units",
            "analysis",
        ):
            if manifest.get(key) != compilation.manifest.get(key):
                bag.error("run.manifest", f"run manifest {key!r} differs from the prepared model")
                return outcome()
        artifacts = manifest.get("artifacts")
        if (
            not isinstance(artifacts, Mapping)
            or artifacts.get("expected") != compilation.manifest["artifacts"]["expected"]
        ):
            bag.error("run.manifest", "expected artifacts differ from the prepared model")
            return outcome()
        solver = manifest.get("solver")
        if isinstance(solver, Mapping):
            notes = solver.get("probe_notes")
            if isinstance(notes, list):
                for note in notes:
                    bag.warning("run.solver.probe", str(note))

        result = import_results(
            manifest,
            inventory,
            handle.workspace,
            self.catalog,
            self.reader,
            self.modal_reader,
            self.publisher,
            bag,
            callbacks=callbacks,
            prefix="run",
        )
        return outcome(result.mapped, result.recovered, result.published, result.modal)
