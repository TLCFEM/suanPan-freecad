"""FreeCAD FEM solver-framework tasks driving a suanPan run."""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from femsolver import run

from ...adapters.vtk.reader import VtkXmlReader
from ...application.service import ActiveRun, AnalysisService
from ...catalog.registry import CATALOG
from ...framework.diagnostics import Diagnostic, DiagnosticError, Severity
from ...framework.execution.protocol import PreparedRun, RunCallbacks, RunHandle
from ...framework.model import CompilationResult, DocumentSnapshot
from ..hdf5.modal import Hdf5ModalReader
from ..suanpan.backend import BackendError, SuanPanBackend
from .extract import ExtractionError, extract_snapshot
from .hostthread import HostThread
from .preferences import executable_preference
from .publish import FreeCADPublisher

__all__ = ["Check", "Prepare", "Results", "Solve", "create_machine"]


@dataclass(slots=True)
class _Session:
    """State shared between the solver-framework tasks of one machine."""

    snapshot: DocumentSnapshot | None = None
    compilation: CompilationResult | None = None
    prepared: PreparedRun | None = None
    handle: RunHandle | None = None
    service: AnalysisService | None = None


_POLL_INTERVAL = 0.05


class _SessionTask:
    """Keep the prepared model and process private to one solver machine."""

    def __init__(self, session: _Session, *args: object) -> None:
        super().__init__(*args)
        self._session = session


def _executable(solver: object) -> str | None:
    value = str(getattr(solver, "Executable", "") or "").strip()
    return value or executable_preference()


def _report_diagnostics(task: run.BaseTask, diagnostics: tuple[Diagnostic, ...]) -> None:
    for item in diagnostics:
        if item.severity is Severity.ERROR:
            task.report.error(item.render())
        elif item.severity is Severity.WARNING:
            task.report.warning(item.render())
        else:
            task.pushStatus(f"{item.render()}\n")


def _has_errors(diagnostics: tuple[Diagnostic, ...]) -> bool:
    return any(item.severity is Severity.ERROR for item in diagnostics)


class _HostTask:
    """Mixin routing a task body onto the host application thread."""

    def __init__(self, host: HostThread | None = None) -> None:
        super().__init__()
        self._host = host

    def _run_on_host(self, function: Callable[[], None]) -> None:
        host = self._host
        if host is None:
            function()
        else:
            host.call(function)


class Machine(run.Machine):
    """Solver-framework machine that serves document work on the host thread.

    FreeCAD's framework executes tasks in a worker thread. Document reads and
    result publication must happen on the host application thread, so the
    machine delegates those task bodies to its :class:`HostThread`.
    """

    def __init__(
        self,
        host: HostThread,
        solver: object,
        directory: str,
        check: run.Check,
        prepare: run.Prepare,
        solve: run.Solve,
        results: run.Results,
        testmode: bool = False,
    ) -> None:
        super().__init__(
            solver=solver,
            directory=directory,
            check=check,
            prepare=prepare,
            solve=solve,
            results=results,
            testmode=testmode,
        )
        self._host = host

    def join(self) -> None:
        """Wait for the worker while keeping host-thread work moving."""
        self._host.wait(self._thread)


class Check(_HostTask, run.Check):
    """Verify the analysis members and the suanPan executable before extraction."""

    def run(self) -> None:
        """Check the analysis and probe the configured executable."""
        self._run_on_host(self._execute)

    def _execute(self) -> None:
        self.pushStatus("Checking analysis members...\n")
        if not self.check_mesh_exists():
            return
        if not self.check_material_exists():
            return
        try:
            backend = SuanPanBackend(_executable(self.solver))
            capabilities = backend.inspect()
        except BackendError as error:
            self.report.error(str(error))
            self.fail()
            return
        self.pushStatus(f"Using suanPan {capabilities.version} at {capabilities.executable}\n")
        if not capabilities.vtk:
            self.report.error("the selected suanPan executable was not built with VTK support")
            self.fail()


class Prepare(_SessionTask, _HostTask, run.Prepare):
    """Extract the document snapshot and write the run workspace."""

    def run(self) -> None:
        """Extract the document and write the deterministic input deck."""
        self._run_on_host(self._execute)

    def _execute(self) -> None:
        self.pushStatus("Extracting analysis and compiling suanPan input...\n")
        state = self._session
        document = self.analysis.Document
        try:
            snapshot, diagnostics = extract_snapshot(document, self.analysis)
        except ExtractionError as error:
            self.report.error(str(error))
            self.fail()
            return
        _report_diagnostics(self, diagnostics)
        if _has_errors(diagnostics):
            self.fail()
            return

        service = AnalysisService(
            CATALOG,
            SuanPanBackend(_executable(self.solver)),
            VtkXmlReader(),
            modal_reader=Hdf5ModalReader(CATALOG),
        )
        try:
            compilation = service.compile(snapshot)
        except DiagnosticError as error:
            _report_diagnostics(self, error.diagnostics)
            self.fail()
            return
        _report_diagnostics(self, compilation.diagnostics)
        if _has_errors(compilation.diagnostics):
            self.fail()
            return

        service.publisher = FreeCADPublisher(
            document,
            self.analysis,
            compilation.fingerprint,
            keep_results=snapshot.solver.keep_results,
        )
        try:
            prepared = service.prepare(
                snapshot,
                Path(self.directory),
                Path(self.directory).name,
                compilation=compilation,
            )
        except Exception as error:
            self.report.error(f"could not prepare the run workspace: {error}")
            self.fail()
            return

        state.snapshot = snapshot
        state.compilation = compilation
        state.prepared = prepared
        state.service = service
        state.handle = None
        self.pushStatus(f"Input deck written to {prepared.workspace.input_path}\n")


class Solve(_SessionTask, run.Solve):
    """Start suanPan, stream its output, and wait for the process to exit."""

    def run(self) -> None:
        """Execute the prepared deck and wait for the solver process."""
        state = self._session
        if state.prepared is None or state.service is None:
            self.report.error("the run was not prepared")
            self.fail()
            return
        self.pushStatus("Executing suanPan...\n")
        callbacks = RunCallbacks(
            on_output=self.pushStatus,
            on_state=lambda state: self.pushStatus(f"suanPan: {state.value}\n"),
        )
        try:
            handle = state.service.backend.start(state.prepared, callbacks)
        except BackendError as error:
            self.report.error(str(error))
            self.fail()
            return
        state.handle = handle
        process = handle.process
        try:
            while getattr(process, "poll", lambda: 0)() is None:
                if self.aborted:
                    self.pushStatus("Cancelling suanPan...\n")
                    state.service.backend.cancel(handle)
                    break
                time.sleep(_POLL_INTERVAL)
        finally:
            state.service.backend.wait(handle)
        if handle.cancelled or handle.exit_code not in (0, None):
            # Failed solves skip Results, so close the run here. The service
            # rejects these handles before invoking any host publication code.
            outcome = state.service.complete(ActiveRun(state.prepared, handle))
            _report_diagnostics(self, outcome.diagnostics)
        if handle.cancelled:
            self.abort()
            return
        if handle.exit_code not in (0, None):
            self.fail()


class Results(_SessionTask, _HostTask, run.Results):
    """Collect, map, and publish the completed run."""

    def run(self) -> None:
        """Map the solver output and publish a native result object."""
        self._run_on_host(self._execute)

    def _execute(self) -> None:
        state = self._session
        if state.prepared is None or state.handle is None or state.service is None:
            self.report.error("the run did not produce a result to import")
            self.fail()
            return
        self.pushStatus("Reading and publishing suanPan results...\n")
        outcome = state.service.complete(ActiveRun(state.prepared, state.handle))
        _report_diagnostics(self, outcome.diagnostics)
        if not outcome.succeeded:
            self.fail()
            return
        analysis_time = "" if outcome.analysis_time is None else f" at t={outcome.analysis_time}"
        if outcome.modal is not None:
            count = len(outcome.modal.modes)
            self.pushStatus(f"Published {count} eigenmode result objects{analysis_time}.\n")
        else:
            published = outcome.published
            name = getattr(published, "Label", None) or getattr(published, "Name", "results")
            self.pushStatus(f"Published result object {name!r}{analysis_time}.\n")
        if state.compilation is not None:
            self.pushStatus(f"Result fingerprint {state.compilation.fingerprint[:16]}...\n")


def create_machine(
    solver: object,
    directory: str,
    testmode: bool = False,
) -> run.Machine:
    """Build the solver-framework machine for one suanPan run."""
    host = HostThread()
    session = _Session()
    return Machine(
        host=host,
        solver=solver,
        directory=directory,
        check=Check(host),
        prepare=Prepare(session, host),
        solve=Solve(session),
        results=Results(session, host),
        testmode=testmode,
    )
