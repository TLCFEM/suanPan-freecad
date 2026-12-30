"""Asynchronous runner tests using a stubbed backend and service."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from suanpan_fem.application.runner import AnalysisRunner
from suanpan_fem.application.service import ActiveRun
from suanpan_fem.application.workspace import WorkspacePolicy
from suanpan_fem.framework.execution.protocol import (
    PreparedRun,
    RunCallbacks,
    RunHandle,
    RunState,
    RunWorkspace,
)


@dataclass
class _Outcome:
    succeeded: bool
    diagnostics: tuple = ()
    published: object | None = None
    analysis_time: float | None = 1.0


class _Process:
    def __init__(self) -> None:
        self.code: int | None = None

    def poll(self) -> int | None:
        return self.code

    def wait(self) -> int:
        if self.code is None:
            self.code = 0
        return self.code


class _Capabilities:
    executable = "suanpan"
    version = "4.4.1"
    vtk = True
    notes = ()


class _Backend:
    def __init__(self) -> None:
        self.cancelled = False

    def cancel(self, handle: RunHandle) -> None:
        self.cancelled = True
        handle.cancelled = True
        if isinstance(handle.process, _Process):
            handle.process.code = -15

    def inspect(self) -> _Capabilities:
        return _Capabilities()


class _Service:
    def __init__(self) -> None:
        self.backend = _Backend()
        self.active: ActiveRun | None = None

    def begin(
        self,
        snapshot: object,
        parent_directory: Path,
        run_id: str,
        callbacks: RunCallbacks | None = None,
        compilation: object | None = None,
        workspace: RunWorkspace | None = None,
    ) -> ActiveRun:
        assert workspace is not None
        hooks = callbacks or RunCallbacks()
        hooks.state(RunState.RUNNING)
        process = _Process()
        handle = RunHandle(
            workspace=workspace,
            command_line=("suanpan",),
            process=process,
        )
        prepared = PreparedRun(
            workspace=workspace,
            compilation=compilation,  # type: ignore[arg-type]
            command_line=("suanpan",),
        )
        self.active = ActiveRun(prepared=prepared, handle=handle)
        return self.active

    def complete(self, active: ActiveRun) -> _Outcome:
        return _Outcome(succeeded=not active.handle.cancelled)


def _runner(tmp_path: Path) -> tuple[AnalysisRunner, _Service]:
    service = _Service()
    runner = AnalysisRunner(service=service, workspace_policy=WorkspacePolicy(tmp_path))
    return runner, service


def test_create_session_reports_running_state(tmp_path: Path) -> None:
    runner, _service = _runner(tmp_path)
    session = runner.create_session(object(), "run")
    assert session.running()
    status = session.status
    assert status.state is RunState.RUNNING
    assert status.run_directory is not None
    assert status.command_line == ("suanpan",)
    assert status.capabilities is not None
    assert status.capabilities.version == "4.4.1"
    assert session.poll() is None


def test_poll_finalises_completed_run(tmp_path: Path) -> None:
    runner, _ = _runner(tmp_path)
    session = runner.create_session(object(), "run")
    process = session.handle.process
    assert isinstance(process, _Process)
    process.code = 0
    outcome = session.poll()
    assert outcome is not None
    assert outcome.succeeded
    assert session.status.state is RunState.COMPLETED
    assert session.poll() is outcome


def test_wait_blocks_and_finalises(tmp_path: Path) -> None:
    runner, _ = _runner(tmp_path)
    session = runner.create_session(object(), "run")
    outcome = session.wait()
    assert outcome.succeeded
    assert session.finished


def test_cancel_marks_session_cancelled(tmp_path: Path) -> None:
    runner, service = _runner(tmp_path)
    session = runner.create_session(object(), "run")
    outcome = session.cancel()
    assert service.backend.cancelled
    assert not outcome.succeeded
    assert session.status.state is RunState.CANCELLED


class _AsyncBackend(_Backend):
    def __init__(self) -> None:
        super().__init__()
        self.force_called = False

    def request_cancel(self, handle: RunHandle) -> None:
        handle.cancelled = True
        if handle.cancel_requested is None:
            handle.cancel_requested = time.monotonic()

    def force_cancel(self, handle: RunHandle) -> None:
        self.force_called = True
        if isinstance(handle.process, _Process):
            handle.process.code = -9


class _AsyncService(_Service):
    def __init__(self) -> None:
        super().__init__()
        self.backend = _AsyncBackend()


def _async_runner(tmp_path: Path) -> tuple[AnalysisRunner, _AsyncService]:
    service = _AsyncService()
    return AnalysisRunner(service=service, workspace_policy=WorkspacePolicy(tmp_path)), service


def test_request_cancel_does_not_block_the_host_thread(tmp_path: Path) -> None:
    runner, service = _async_runner(tmp_path)
    session = runner.create_session(object(), "run")
    assert session.request_cancel() is None
    assert session.handle.cancelled
    assert session.running()
    assert session.poll() is None
    assert not service.backend.force_called


def test_poll_escalates_a_hung_cancelled_process(tmp_path: Path) -> None:
    runner, service = _async_runner(tmp_path)
    session = runner.create_session(object(), "run")
    session.request_cancel()
    session.handle.cancel_requested = time.monotonic() - 10.0
    assert session.poll() is None
    assert service.backend.force_called
    outcome = session.poll()
    assert outcome is not None
    assert not outcome.succeeded
    assert session.status.state is RunState.CANCELLED


def test_overlapping_sessions_keep_their_own_publishers(tmp_path):
    runner, service = _runner(tmp_path)
    default = service.publisher = object()
    first, second = object(), object()
    a = runner.create_session(object(), publisher=first)
    b = runner.create_session(object(), publisher=second)
    c = runner.create_session(object())
    assert a.service.publisher is first
    assert b.service.publisher is second
    assert c.service.publisher is default
    assert service.publisher is default
    assert a.service.backend is b.service.backend is service.backend


def test_blocking_wait_escalates_after_cancel(tmp_path):
    runner, service = _async_runner(tmp_path)
    session = runner.create_session(object())
    session.request_cancel()
    session.handle.cancel_requested = time.monotonic() - 10
    assert not session.wait().succeeded
    assert service.backend.force_called
    assert session.status.state is RunState.CANCELLED


def test_late_cancel_preserves_finished_result(tmp_path):
    runner, service = _runner(tmp_path)
    session = runner.create_session(object())
    session.handle.process.code = 0
    assert session.cancel().succeeded
    assert not service.backend.cancelled
    assert session.status.state is RunState.COMPLETED
