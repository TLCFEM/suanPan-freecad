"""FreeCAD FEM solver-framework tasks driving a suanPan run."""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path

from femsolver import run

from ...adapters.suanpan.backend import BackendError, SuanPanBackend
from ...adapters.vtk.reader import VtkXmlReader
from ...application.service import ActiveRun, AnalysisService
from ...catalog.registry import CATALOG
from ...framework.diagnostics import Diagnostic, DiagnosticError, Severity
from ...framework.execution.protocol import PreparedRun, RunCallbacks, RunHandle
from ...framework.model import CompilationResult, DocumentSnapshot
from .extract import ExtractionError, extract_snapshot
from .preferences import executable_preference
from .publish import FreeCADPublisher

__all__ = ["Check", "Machine", "Prepare", "Results", "Solve"]


@dataclass(slots=True)
class _Session:
    """State shared between the solver-framework tasks of one directory."""

    snapshot: DocumentSnapshot | None = None
    compilation: CompilationResult | None = None
    prepared: PreparedRun | None = None
    handle: RunHandle | None = None
    service: AnalysisService | None = None


_sessions: dict[str, _Session] = {}

_POLL_INTERVAL = 0.05


def _state(directory: str) -> _Session:
    return _sessions.setdefault(directory, _Session())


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


class _HostDispatcher:
    """Run document-bound work on the thread that owns the FreeCAD document."""

    def __init__(self) -> None:
        self._host_thread = threading.get_ident()
        self._lock = threading.Lock()
        self._queue: deque[tuple[Callable[[], object], Future[object]]] = deque()
        self._wake: Callable[[], None] | None = None
        self._wake_owner: object | None = None

    def bind(self, owner: object, wake: Callable[[], None]) -> None:
        """Keep a Qt invoker alive and use *wake* to schedule host draining."""
        self._wake_owner = owner
        self._wake = wake

    def call(self, function: Callable[[], object]) -> object:
        """Execute *function* on the host thread and return its result."""
        if threading.get_ident() == self._host_thread:
            return function()
        future: Future[object] = Future()
        with self._lock:
            self._queue.append((function, future))
        wake = self._wake
        if wake is not None:
            wake()
        return future.result()

    def drain(self) -> None:
        """Execute every queued host call on the host thread."""
        while True:
            with self._lock:
                if not self._queue:
                    return
                function, future = self._queue.popleft()
            if not future.set_running_or_notify_cancel():
                continue
            try:
                result = function()
            except BaseException as error:
                future.set_exception(error)
            else:
                future.set_result(result)


def _create_host_dispatcher() -> _HostDispatcher:
    dispatcher = _HostDispatcher()
    try:
        import FreeCAD

        if not getattr(FreeCAD, "GuiUp", False):
            return dispatcher
        from PySide6 import QtCore
    except ImportError:
        return dispatcher

    class _HostInvoker(QtCore.QObject):
        drain_requested = QtCore.Signal()

        def __init__(self) -> None:
            super().__init__()
            self.drain_requested.connect(self._drain, QtCore.Qt.ConnectionType.QueuedConnection)

        @QtCore.Slot()
        def _drain(self) -> None:
            dispatcher.drain()

    invoker = _HostInvoker()
    dispatcher.bind(invoker, invoker.drain_requested.emit)
    return dispatcher


class _HostTask:
    """Mixin routing a task body onto the host application thread."""

    _host_call: Callable[[Callable[[], object]], object] | None = None

    def _run_on_host(self, function: Callable[[], None]) -> None:
        call = self._host_call
        if call is None:
            function()
        else:
            call(function)


class Machine(run.Machine):
    """Solver-framework machine that serves document work on the host thread.

    FreeCAD's framework executes tasks in a worker thread. Document reads and
    result publication must happen on the host application thread, so the
    machine hands those task bodies back to the thread that started it. In a
    blocking run the host thread waits in :meth:`join` and drains the pending
    work directly; in an asynchronous GUI run a queued Qt invocation drains it.
    """

    def __init__(
        self,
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
        self._host = _create_host_dispatcher()

    def _confTasks(self) -> None:  # noqa: N802 - FreeCAD solver-framework hook
        super()._confTasks()
        for task in (self.check, self.prepare, self.solve, self.results):
            task._host_call = self._host.call

    def join(self) -> None:
        """Wait for the worker while keeping host-thread work moving."""
        thread = self._thread
        if thread is None:
            self._host.drain()
            return
        while thread.is_alive():
            self._host.drain()
            thread.join(timeout=0.01)
        self._host.drain()
        thread.join()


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


class Prepare(_HostTask, run.Prepare):
    """Extract the document snapshot and write the run workspace."""

    def run(self) -> None:
        """Extract the document and write the deterministic input deck."""
        self._run_on_host(self._execute)

    def _execute(self) -> None:
        self.pushStatus("Extracting analysis and compiling suanPan input...\n")
        state = _state(self.directory)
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


class Solve(run.Solve):
    """Start suanPan, stream its output, and wait for the process to exit."""

    def run(self) -> None:
        """Execute the prepared deck and wait for the solver process."""
        state = _state(self.directory)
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
        if handle.cancelled:
            self.abort()
            return
        if handle.exit_code not in (0, None):
            self.report.error(f"suanPan exited with code {handle.exit_code}")
            self.fail()


class Results(_HostTask, run.Results):
    """Collect, map, and publish the completed run."""

    def run(self) -> None:
        """Map the solver output and publish a native result object."""
        self._run_on_host(self._execute)

    def _execute(self) -> None:
        state = _state(self.directory)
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
        published = outcome.published
        name = getattr(published, "Label", None) or getattr(published, "Name", "results")
        analysis_time = "" if outcome.analysis_time is None else f" at t={outcome.analysis_time}"
        self.pushStatus(f"Published result object {name!r}{analysis_time}.\n")
        if state.compilation is not None:
            self.pushStatus(f"Result fingerprint {state.compilation.fingerprint[:16]}...\n")
