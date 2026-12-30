"""GUI-independent run status tracking and solver-log parsing."""

from __future__ import annotations

import contextlib
import re
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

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

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_ANALYSIS_TIME = re.compile(r"Current Analysis Time:\s*([-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?)")
_ERROR_LINE = re.compile(r"\[(?:ERROR|FATAL)\]\s*(.+)")
_WARNING_LINE = re.compile(r"\[WARNING\]\s*(.+)")

_TERMINAL_STATES = frozenset({RunState.COMPLETED, RunState.FAILED, RunState.CANCELLED})
_ACTIVE_STATES = frozenset({RunState.PREPARING, RunState.RUNNING})


def strip_terminal_sequences(text: str) -> str:
    """Return *text* without ANSI terminal control sequences."""
    return _ANSI.sub("", text)


@dataclass(frozen=True, slots=True)
class LogScan:
    """Diagnostics and solver-reported values parsed from a run log."""

    diagnostics: tuple[Diagnostic, ...] = ()
    analysis_time: float | None = None

    @property
    def fatal(self) -> tuple[Diagnostic, ...]:
        """Return the error diagnostics that invalidate a run."""
        return tuple(item for item in self.diagnostics if item.severity is Severity.ERROR)


def parse_log(text: str) -> LogScan:
    """Parse solver terminal output into diagnostics and reported values.

    Recognised fatal and warning lines become error and warning diagnostics. A solver-reported
    analysis time is captured when present. Lines that are not recognised are ignored.
    """
    bag = DiagnosticBag()
    analysis_time: float | None = None
    for raw_line in strip_terminal_sequences(text).splitlines():
        line = raw_line.strip()
        if not line:
            continue
        time_match = _ANALYSIS_TIME.search(line)
        if time_match is not None:
            with contextlib.suppress(ValueError):
                analysis_time = float(time_match.group(1))
        error_match = _ERROR_LINE.search(line)
        if error_match is not None:
            message = error_match.group(1).strip()
            bag.error("solver.log.error", message)
            continue
        warning_match = _WARNING_LINE.search(line)
        if warning_match is not None:
            bag.warning("solver.log.warning", warning_match.group(1).strip())
    return LogScan(diagnostics=bag.items, analysis_time=analysis_time)


def scan_log(path: Path | None, bag: DiagnosticBag) -> float | None:
    """Collect persisted solver diagnostics and return the reported analysis time."""
    if path is None:
        return None
    try:
        if path.is_symlink():
            raise ValueError("the solver log must not be a symbolic link")
        scan = parse_log(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError) as error:
        bag.error("solver.log.read", f"could not read solver log: {error}")
        return None
    bag.extend(scan.diagnostics)
    return scan.analysis_time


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
        return self._diagnostics.items

    @property
    def fatal_errors(self) -> tuple[Diagnostic, ...]:
        """Return fatal solver-log diagnostics."""
        return tuple(item for item in self._diagnostics.items if item.severity is Severity.ERROR)

    def set_state(self, state: RunState) -> None:
        """Record a lifecycle transition and update the elapsed-time window."""
        if state in _ACTIVE_STATES and self._started is None:
            self._started = self.clock()
        if state in _TERMINAL_STATES:
            self._finished = self.clock()
        self._state = state

    def output(self, text: str) -> None:
        """Record one decoded output chunk and parse it for status information."""
        cleaned = strip_terminal_sequences(text)
        for line in cleaned.splitlines():
            if line:
                self._tail.append(line)
                self._sequence += 1
        scan = parse_log(cleaned)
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
        self._analysis_time = None
        self._sequence = 0
        self._tail.clear()
        self._diagnostics = DiagnosticBag()

    def status(self) -> BackendStatus:
        """Return an immutable snapshot of the current status."""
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
            analysis_time=self._analysis_time,
            log_tail=tuple(self._tail),
            log_sequence=self._sequence,
            diagnostics=self._diagnostics.items,
        )

    def _elapsed(self) -> float:
        if self._started is None:
            return 0.0
        end = self._finished if self._finished is not None else self.clock()
        return max(0.0, end - self._started)
