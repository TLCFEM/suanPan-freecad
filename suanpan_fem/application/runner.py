"""Asynchronous run sessions shared by GUI and headless entry points."""

from __future__ import annotations

import contextlib
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from ..framework.execution.protocol import (
    BackendStatus,
    PreparedRun,
    RunCallbacks,
    RunHandle,
    RunState,
)
from ..framework.model import CompilationResult, DocumentSnapshot
from .service import ActiveRun, AnalysisService, RunOutcome
from .status import StatusTracker
from .workspace import WorkspacePolicy

__all__ = ["AnalysisRunner", "RunSession"]


@dataclass(slots=True)
class RunSession:
    """One asynchronously executing analysis run.

    The session owns the status tracker, so a GUI can poll :meth:`poll` from a timer on the host
    thread and only touch the document once the solver process has exited. Mapping and
    publication therefore always run on the caller's thread.
    """

    service: AnalysisService
    tracker: StatusTracker
    active: ActiveRun
    _outcome: RunOutcome | None = None

    @property
    def handle(self) -> RunHandle:
        """Return the backend run handle."""
        return self.active.handle

    @property
    def prepared(self) -> PreparedRun:
        """Return the prepared run."""
        return self.active.prepared

    @property
    def status(self) -> BackendStatus:
        """Return an immutable status snapshot."""
        return self.tracker.status()

    @property
    def finished(self) -> bool:
        """Return whether the run has been finalised."""
        return self._outcome is not None

    @property
    def outcome(self) -> RunOutcome | None:
        """Return the final outcome once available."""
        return self._outcome

    def running(self) -> bool:
        """Return whether the solver process is still alive."""
        if self._outcome is not None:
            return False
        process = self.active.process
        if process is None:
            return False
        poll = getattr(process, "poll", None)
        return True if poll is None else poll() is None

    def poll(self) -> RunOutcome | None:
        """Finalise and return the outcome once the process has exited, otherwise ``None``."""
        if self._outcome is not None:
            return self._outcome
        if self.running():
            return None
        self._outcome = self.service.complete(self.active)
        self.tracker.add_diagnostics(self._outcome.diagnostics)
        if self.active.handle.cancelled:
            state = RunState.CANCELLED
        elif self._outcome.succeeded:
            state = RunState.COMPLETED
        else:
            state = RunState.FAILED
        self.tracker.set_state(state)
        return self._outcome

    def wait(self) -> RunOutcome:
        """Block until the run completes and return its outcome."""
        process = self.active.process
        wait = getattr(process, "wait", None)
        if wait is not None and not self.finished:
            wait()
        outcome = self.poll()
        assert outcome is not None
        return outcome

    def cancel(self) -> RunOutcome:
        """Cancel the solver process and return the cancelled outcome."""
        if self._outcome is not None:
            return self._outcome
        self.service.backend.cancel(self.active.handle)
        return self.wait()


@dataclass(slots=True)
class AnalysisRunner:
    """Create run sessions below a workspace policy and drive them to completion."""

    service: AnalysisService
    workspace_policy: WorkspacePolicy = field(default_factory=WorkspacePolicy.default)

    def new_run_id(self) -> str:
        """Return a timestamp-based run identifier."""
        return datetime.now().strftime("%Y%m%d-%H%M%S-%f")

    def create_session(
        self,
        snapshot: DocumentSnapshot,
        run_id: str | None = None,
        compilation: CompilationResult | None = None,
        publisher: object | None = None,
    ) -> RunSession:
        """Compile, prepare, and start one run without waiting for it.

        A caller that already compiled the snapshot passes *compilation* to keep the
        publisher fingerprint consistent. An optional *publisher* is installed on the
        service before the run starts and is used when the result is finalised.
        """
        identifier = run_id or self.new_run_id()
        workspace = self.workspace_policy.create(identifier)
        tracker = StatusTracker()
        callbacks = RunCallbacks(on_output=tracker.output, on_state=tracker.set_state)
        if publisher is not None:
            self.service.publisher = publisher
        active = self.service.begin(
            snapshot,
            workspace.directory.parent,
            identifier,
            callbacks,
            compilation=compilation,
            workspace=workspace,
        )
        tracker.prepared(active.prepared)
        tracker.process(getattr(active.process, "pid", None))
        with contextlib.suppress(Exception):
            tracker.version = self.service.backend.inspect().version
        return RunSession(service=self.service, tracker=tracker, active=active)

    def run_blocking(
        self,
        snapshot: DocumentSnapshot,
        run_id: str | None = None,
    ) -> RunOutcome:
        """Compile, run, import, and optionally publish in one blocking call."""
        return self.create_session(snapshot, run_id).wait()

    def prune(self) -> tuple[Path, ...]:
        """Remove old run directories according to the workspace policy."""
        return self.workspace_policy.prune()

    def wait_for(self, session: RunSession, timeout: float | None = None) -> RunOutcome | None:
        """Poll a session until it finishes or *timeout* seconds elapse."""
        deadline = None if timeout is None else time.monotonic() + timeout
        while not session.finished:
            outcome = session.poll()
            if outcome is not None:
                return outcome
            if deadline is not None and time.monotonic() >= deadline:
                return None
            time.sleep(0.02)
        return session.outcome
