"""GUI-independent run status tracking and solver-log parsing."""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import Lock

from ..adapters.suanpan.log import (
    LogScan,
    parse_log,
    parse_log_lines,
    scan_log,
    strip_terminal_sequences,
)
from ..framework.diagnostics import Diagnostic, DiagnosticBag, Severity
from ..framework.execution.protocol import (
    BackendCapabilities,
    BackendStatus,
    PreparedRun,
    RunState,
)

__all__ = [
    "LogScan",
    "StatusTracker",
    "parse_log",
    "scan_log",
    "strip_terminal_sequences",
]

_TERMINAL_STATES = frozenset({RunState.COMPLETED, RunState.FAILED, RunState.CANCELLED})
_ACTIVE_STATES = frozenset({RunState.PREPARING, RunState.RUNNING})


@dataclass(slots=True)
class StatusTracker:
    """Mutable status built from execution callbacks and solver output.

    The tracker is deliberately free of FreeCAD and Qt types so it can be shared by the GUI panel
    and headless callers. :meth:`status` returns an immutable :class:`BackendStatus` snapshot.
    """

    executable: str | None = None
    version: str | None = None
    capabilities: BackendCapabilities | None = None
    log_lines: int = 200
    clock: Callable[[], float] = time.monotonic
    _state: RunState = RunState.IDLE
    _run_directory: str | None = None
    _input_path: str | None = None
    _command_line: tuple[str, ...] = ()
    _process_id: int | None = None
    _started: float | None = None
    _finished: float | None = None
    _analysis_time: float | None = None
    _sequence: int = 0
    # The backend output thread writes these fields while the GUI polls status().
    _output_lock: Lock = field(default_factory=Lock, init=False, repr=False, compare=False)
    _tail: deque[str] = field(init=False)
    _diagnostics: DiagnosticBag = field(default_factory=DiagnosticBag, init=False)

    def __post_init__(self) -> None:
        self._tail = deque(maxlen=max(1, self.log_lines))

    @property
    def state(self) -> RunState:
        """Return the current lifecycle state."""
        return self._state

    @property
    def analysis_time(self) -> float | None:
        """Return the solver-reported analysis time, when available."""
        return self._analysis_time

    @property
    def diagnostics(self) -> tuple[Diagnostic, ...]:
        """Return every diagnostic observed so far."""
        with self._output_lock:
            return self._diagnostics.items

    @property
    def fatal_errors(self) -> tuple[Diagnostic, ...]:
        """Return fatal solver-log diagnostics."""
        return tuple(item for item in self.diagnostics if item.severity is Severity.ERROR)

    def set_state(self, state: RunState) -> None:
        """Record a lifecycle transition and update the elapsed-time window."""
        if state in _ACTIVE_STATES and self._started is None:
            self._started = self.clock()
        if state in _TERMINAL_STATES:
            self._finished = self.clock()
        self._state = state

    def output(self, text: str) -> None:
        """Record one decoded output chunk and parse it for status information."""
        lines = strip_terminal_sequences(text).splitlines()
        scan = parse_log_lines(lines)
        with self._output_lock:
            for line in lines:
                if line:
                    self._tail.append(line)
                    self._sequence += 1
            self._diagnostics.extend(scan.diagnostics)
            if scan.analysis_time is not None:
                self._analysis_time = scan.analysis_time

    def probe(self, capabilities: BackendCapabilities) -> None:
        """Record the probed executable and its capabilities."""
        self.capabilities = capabilities
        self.executable = capabilities.executable
        self.version = capabilities.version

    def prepared(self, prepared: PreparedRun) -> None:
        """Record the prepared workspace and command line."""
        workspace = prepared.workspace
        self._run_directory = str(workspace.directory)
        self._input_path = str(workspace.input_path)
        self._command_line = tuple(prepared.command_line)
        if self._command_line:
            self.executable = self._command_line[0]

    def process(self, process_id: int | None) -> None:
        """Record the started process identifier."""
        self._process_id = process_id

    def add_diagnostics(self, diagnostics: tuple[Diagnostic, ...] | list[Diagnostic]) -> None:
        """Record diagnostics produced outside the solver log."""
        with self._output_lock:
            self._diagnostics.extend(diagnostics)

    def reset(self) -> None:
        """Return the tracker to its idle state, clearing output and diagnostics."""
        self._state = RunState.IDLE
        self.executable = None
        self.version = None
        self.capabilities = None
        self._run_directory = None
        self._input_path = None
        self._command_line = ()
        self._process_id = None
        self._started = None
        self._finished = None
        with self._output_lock:
            self._analysis_time = None
            self._sequence = 0
            self._tail.clear()
            self._diagnostics = DiagnosticBag()

    def status(self) -> BackendStatus:
        """Return an immutable snapshot of the current status."""
        with self._output_lock:
            tail = tuple(self._tail)
            sequence = self._sequence
            analysis_time = self._analysis_time
            diagnostics = self._diagnostics.items
        return BackendStatus(
            state=self._state,
            executable=self.executable,
            version=self.version,
            capabilities=self.capabilities,
            run_directory=self._run_directory,
            input_path=self._input_path,
            command_line=self._command_line,
            process_id=self._process_id,
            elapsed=self._elapsed(),
            analysis_time=analysis_time,
            log_tail=tail,
            log_sequence=sequence,
            diagnostics=diagnostics,
        )

    def _elapsed(self) -> float:
        if self._started is None:
            return 0.0
        end = self._finished if self._finished is not None else self.clock()
        return max(0.0, end - self._started)
