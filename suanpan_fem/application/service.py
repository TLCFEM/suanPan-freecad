"""Use-case orchestration for compiling, executing, importing, and publishing runs."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING

from ..framework.compiler import compile_snapshot
from ..framework.diagnostics import Diagnostic, DiagnosticBag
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
from ..framework.results.mapping import map_datasets
from ..framework.results.model import MappedResult, ModalResult, RecoveredResult
from ..framework.results.recovery import recover
from .status import parse_log

__all__ = ["ActiveRun", "AnalysisService", "RunOutcome"]

if TYPE_CHECKING:
    from ..catalog.registry import CapabilityCatalog


OutcomeBuilder = Callable[..., "RunOutcome"]
"""Build a run outcome from the artifacts accumulated so far."""


@dataclass(frozen=True, slots=True)
class ActiveRun:
    """A prepared run whose solver process has been started."""

    prepared: PreparedRun
    handle: RunHandle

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
        from ..framework.diagnostics import Severity

        return not any(item.severity is Severity.ERROR for item in self.diagnostics)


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
        return ActiveRun(prepared=prepared, handle=handle)

    def complete(self, active: ActiveRun, callbacks: RunCallbacks | None = None) -> RunOutcome:
        """Wait for an active run, then collect, map, and optionally publish."""
        hooks = callbacks or RunCallbacks()
        code = self.backend.wait(active.handle)
        if active.handle.cancelled:
            hooks.state(RunState.CANCELLED)
        elif code != 0:
            hooks.state(RunState.FAILED)
        inventory = self.backend.collect_outputs(active.handle)
        return self._finalize(active.prepared.compilation, active.handle, inventory, hooks)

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
    ) -> RunOutcome:
        bag = DiagnosticBag()
        analysis_time = _scan_log(inventory.log_path, bag)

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

        if handle.cancelled:
            bag.error("run.cancelled", "the solver run was cancelled")
        elif inventory.exit_code not in (0, None):
            bag.error(
                "run.exit",
                f"the solver exited with code {inventory.exit_code}; see {inventory.log_path}",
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

        if not handle.workspace.manifest_path.is_file():
            bag.error("run.manifest", "the run manifest is missing")
            return outcome()
        manifest = json.loads(handle.workspace.manifest_path.read_text(encoding="utf-8"))
        solver = manifest.get("solver", {})
        for note in solver.get("probe_notes", ()):
            bag.warning("run.solver.probe", str(note))

        if compilation.compiled.modal is not None:
            return self._finalize_modal(
                handle.workspace, inventory, manifest, callbacks, bag, outcome
            )

        callbacks.state(RunState.COLLECTING)
        try:
            datasets = self.reader.read(inventory)
        except Exception as error:
            bag.error("run.reader", f"could not read result datasets: {error}")
            return outcome()

        callbacks.state(RunState.MAPPING)
        mapped, _ = map_datasets(datasets, manifest, self.catalog)
        recovered = recover(mapped, manifest, self.catalog)
        bag.extend(recovered.diagnostics)
        if bag.has_errors():
            return outcome(mapped, recovered)

        published = None
        if self.publisher is not None:
            callbacks.state(RunState.PUBLISHING)
            publish = getattr(self.publisher, "publish", None)
            if publish is not None:
                try:
                    published = publish(recovered, handle.workspace)
                except Exception as error:
                    bag.error("run.publish", f"could not publish results: {error}")
        if bag.has_errors():
            return outcome(mapped, recovered)
        callbacks.state(RunState.COMPLETED)
        return outcome(mapped, recovered, published)

    def _finalize_modal(
        self,
        workspace: RunWorkspace,
        inventory: OutputInventory,
        manifest: Mapping[str, object],
        callbacks: RunCallbacks,
        bag: DiagnosticBag,
        outcome: OutcomeBuilder,
    ) -> RunOutcome:
        """Read and publish the modal recorder output of an eigen analysis."""
        callbacks.state(RunState.COLLECTING)
        if self.modal_reader is None:
            bag.error(
                "run.modal.reader",
                "the analysis is an eigen analysis but no modal result reader is configured",
            )
            return outcome()
        try:
            modal = self.modal_reader.read_modal(inventory, manifest)
        except Exception as error:
            bag.error("run.modal.reader", f"could not read modal results: {error}")
            return outcome()
        bag.extend(modal.diagnostics)
        if bag.has_errors():
            return outcome(modal=modal)

        published = None
        if self.publisher is not None:
            callbacks.state(RunState.PUBLISHING)
            publish = getattr(self.publisher, "publish_modal", None)
            if publish is not None:
                try:
                    published = publish(modal, workspace)
                except Exception as error:
                    bag.error("run.publish", f"could not publish results: {error}")
        if bag.has_errors():
            return outcome(modal=modal)
        callbacks.state(RunState.COMPLETED)
        return outcome(modal=modal, published=published)


def _scan_log(log_path: object, bag: DiagnosticBag) -> float | None:
    """Parse a run log into diagnostics and return the solver-reported analysis time."""
    if log_path is None:
        return None
    path = Path(log_path)
    if not path.is_file():
        return None
    scan = parse_log(path.read_text(encoding="utf-8", errors="replace"))
    bag.extend(scan.diagnostics)
    return scan.analysis_time
