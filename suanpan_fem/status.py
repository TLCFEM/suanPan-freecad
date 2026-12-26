# Copyright (C) 2017-2027 Theodore Chang
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.

"""Live status of the suanPan backend.

The module deliberately does not import FreeCAD or Qt.  The runner updates the
:class:`BackendStatus` objects, the GUI reads them, and the headless examples
print them.  Keeping the model free of GUI dependencies means it can be tested
with plain Python and works in ``freecadcmd`` sessions as well.
"""

from __future__ import annotations

import contextlib
import enum
import os
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .constants import LOG_FILE_NAME

_ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
_BINARY_VERSION = re.compile(r"The binary \(([^)]+)\) is compiled")
_ANALYSIS_TIME = re.compile(r"Current Analysis Time:\s*([0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?)")
_LOG_NAME = LOG_FILE_NAME
_MAX_OUTPUT_LINES = 1000


def strip_ansi(text: str) -> str:
    """Return *text* without terminal colour/format escape sequences."""

    return _ANSI_ESCAPE.sub("", text)


class State(str, enum.Enum):
    """Lifecycle of one suanPan backend run."""

    IDLE = "idle"
    PREPARING = "preparing"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def label(self) -> str:
        return {
            State.IDLE: "Idle",
            State.PREPARING: "Preparing input",
            State.RUNNING: "Running",
            State.COMPLETED: "Completed",
            State.FAILED: "Failed",
            State.CANCELLED: "Cancelled",
        }[self]

    @property
    def active(self) -> bool:
        return self in (State.PREPARING, State.RUNNING)

    @property
    def finished(self) -> bool:
        return self in (State.COMPLETED, State.FAILED, State.CANCELLED)


@dataclass(frozen=True)
class BackendInfo:
    """Result of inspecting the configured suanPan executable."""

    path: str = ""
    version: str = ""
    vtk: bool = False
    available: bool = False
    detail: str = ""

    @property
    def label(self) -> str:
        if not self.available:
            return "Not found"
        if self.version:
            return f"suanPan {self.version}"
        return "Available"


_PROBE_CACHE: dict[tuple[str, int, int], BackendInfo] = {}


def probe_binary(path: str | Path | None, timeout: float = 10.0) -> BackendInfo:
    """Inspect a suanPan executable without running an analysis.

    The result is cached by path, modification time and size, so opening the
    status panel repeatedly does not spawn a process every time.
    """

    if path is None or not str(path).strip():
        return BackendInfo(detail="The suanPan executable could not be found.")

    binary = Path(str(path)).expanduser()
    try:
        stat = binary.stat()
    except OSError as error:
        return BackendInfo(
            path=str(binary), detail=f"Cannot access the suanPan executable: {error}"
        )

    if not binary.is_file():
        return BackendInfo(
            path=str(binary), detail=f"The suanPan executable is not a file: {binary}"
        )
    if not os.access(binary, os.X_OK):
        return BackendInfo(
            path=str(binary), detail=f"The suanPan executable is not executable: {binary}"
        )

    try:
        key = (str(binary.resolve()), stat.st_mtime_ns, stat.st_size)
    except OSError:
        key = (str(binary), stat.st_mtime_ns, stat.st_size)
    if key in _PROBE_CACHE:
        return _PROBE_CACHE[key]

    run_options = {}
    if os.name == "nt":
        # Avoid flashing a console window when probing from the FreeCAD GUI.
        run_options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            [str(binary), "-v"],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            check=False,
            **run_options,
        )
    except (OSError, subprocess.SubprocessError) as error:
        info = BackendInfo(
            path=str(binary),
            available=True,
            detail=f"Could not query the suanPan version: {error}",
        )
    else:
        output = strip_ansi(completed.stdout + completed.stderr)
        version = ""
        match = _BINARY_VERSION.search(output)
        if match:
            version = match.group(1).strip()
        info = BackendInfo(
            path=str(binary),
            version=version,
            vtk="visualisation support is implemented via VTK" in output,
            available=True,
            detail=""
            if completed.returncode == 0
            else f"suanPan -v exited with {completed.returncode}",
        )

    _PROBE_CACHE[key] = info
    return info


def probe_solver(solver=None) -> BackendInfo:
    """Locate the executable configured for *solver* and inspect it."""

    try:
        from .binary import BinaryLocator

        locator = BinaryLocator(solver)
        binary = locator.find()
    except Exception as error:  # FreeCAD is optional for this module's tests
        return BackendInfo(detail=f"Could not search for the suanPan executable: {error}")
    if binary is None:
        return BackendInfo(
            detail=locator.last_problem or "The suanPan executable could not be found."
        )
    return probe_binary(binary)


class BackendStatus:
    """Mutable status record for one solver object.

    A status object is intentionally small.  The runner calls :meth:`begin`,
    :meth:`started`, :meth:`append_output` and :meth:`finish`; observers such
    as the dock panel subscribe with :meth:`subscribe`.
    """

    def __init__(self, key: tuple[str, str] | None = None, solver=None):
        self.key = key
        self.solver = solver
        self.state = State.IDLE
        self.message = "No suanPan analysis has run yet."
        self.error = ""
        self.binary = ""
        self.version = ""
        self.vtk = False
        self.backend_available = False
        self.backend_detail = ""
        self.working_directory = ""
        self.command = ""
        self.input_path = ""
        self.pid = 0
        self.exit_code: int | None = None
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self.analysis_time: float | None = None
        self.last_output = ""
        self.revision = 0
        self._output: list[str] = []
        self._pending = ""
        self._listeners: list[Callable[[BackendStatus], None]] = []

    @property
    def active(self) -> bool:
        return self.state.active

    @property
    def elapsed(self) -> float:
        if self.started_at is None:
            return 0.0
        end = self.finished_at if self.finished_at is not None else time.monotonic()
        return max(0.0, end - self.started_at)

    @property
    def output(self) -> str:
        return "\n".join(self._output)

    @property
    def log_path(self) -> Path | None:
        if not self.working_directory:
            return None
        return Path(self.working_directory) / _LOG_NAME

    @property
    def succeeded(self) -> bool:
        return self.state is State.COMPLETED

    def subscribe(self, callback: Callable[[BackendStatus], None]) -> None:
        if callback not in self._listeners:
            self._listeners.append(callback)

    def unsubscribe(self, callback: Callable[[BackendStatus], None]) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def begin(self, working_directory: str = "") -> None:
        """Start a new run; this resets the previous result and output."""

        self.state = State.PREPARING
        self.message = "Preparing the suanPan input deck."
        self.error = ""
        self.command = ""
        self.input_path = ""
        self.pid = 0
        self.exit_code = None
        self.analysis_time = None
        self.last_output = ""
        self.started_at = time.monotonic()
        self.finished_at = None
        self.working_directory = str(working_directory)
        self._output.clear()
        self._pending = ""
        self._changed()

    def set_backend(self, info: BackendInfo) -> None:
        self.binary = info.path
        self.version = info.version
        self.vtk = info.vtk
        self.backend_available = info.available
        self.backend_detail = info.detail
        self._changed()

    def set_command(self, command: str) -> None:
        self.command = command
        self._changed()

    def set_input(self, input_path: str | Path) -> None:
        self.input_path = str(input_path)
        self.message = f"Input deck written: {Path(input_path).name}"
        self._changed()

    def set_message(self, message: str) -> None:
        self.message = message
        self._changed()

    def started(self, pid: int = 0, command: str = "") -> None:
        self.state = State.RUNNING
        self.pid = int(pid)
        if command:
            self.command = command
        self.message = "suanPan is solving the model."
        self._changed()

    def append_output(self, text: str) -> None:
        """Append captured process output and notify observers."""

        if not text:
            return
        text = strip_ansi(text).replace("\r\n", "\n").replace("\r", "\n")
        self._pending += text
        changed = False
        while "\n" in self._pending:
            line, self._pending = self._pending.split("\n", 1)
            changed = self._add_line(line) or changed
        if changed:
            self._changed()

    def finish(self, exit_code: int | None = None, error: str | None = None) -> None:
        """Mark the run complete or failed and flush a final partial line."""

        if self.state is State.CANCELLED:
            return
        if self._pending:
            self._add_line(self._pending)
            self._pending = ""
        self.finished_at = time.monotonic()
        self.exit_code = exit_code
        self.pid = 0
        if error:
            self.state = State.FAILED
            self.error = str(error)
            self.message = "suanPan did not complete successfully."
        else:
            self.state = State.COMPLETED
            self.error = ""
            self.message = f"Analysis completed in {self.elapsed:.2f} s."
        self._changed()

    def completed(self, exit_code: int | None = None) -> None:
        self.finish(exit_code=exit_code)

    def fail(self, error: str, exit_code: int | None = None) -> None:
        self.finish(exit_code=exit_code, error=error)

    def cancel(self) -> None:
        if not self.active:
            return
        if self._pending:
            self._add_line(self._pending)
            self._pending = ""
        self.state = State.CANCELLED
        self.finished_at = time.monotonic()
        self.pid = 0
        self.exit_code = None
        self.error = ""
        self.message = "The suanPan analysis was cancelled."
        self._changed()

    def summary(self) -> list[tuple[str, str]]:
        """Return label/value pairs used by the dock panel."""

        rows = [
            ("State", self.state.label),
            ("Backend", self.binary or "Not found"),
            ("Version", self.version or "unknown"),
            ("Solver", self.key[1] if self.key else ""),
            ("Working directory", self.working_directory or "—"),
            ("Elapsed", format_duration(self.elapsed)),
            ("Exit code", "" if self.exit_code is None else str(self.exit_code)),
            ("Message", self.message),
        ]
        if self.analysis_time is not None:
            rows.insert(6, ("Analysis time", f"{self.analysis_time:g}"))
        if self.last_output:
            rows.append(("Last output", self.last_output))
        return [(label, value) for label, value in rows if value]

    def describe(self) -> str:
        """Return a compact multi-line status report for consoles/tests."""

        lines = [f"suanPan backend status: {self.state.label}"]
        for label, value in self.summary():
            if label == "State":
                continue
            lines.append(f"  {label}: {value}")
        if self.error:
            lines.append(f"  Error: {self.error}")
        return "\n".join(lines)

    def _add_line(self, line: str) -> bool:
        line = line.rstrip()
        if not line.strip():
            return False
        self._output.append(line)
        if len(self._output) > _MAX_OUTPUT_LINES:
            del self._output[: len(self._output) - _MAX_OUTPUT_LINES]
        # The suanPan banner is drawn with ASCII art; it is not useful as the
        # "last output" line shown in the status panel.
        if not line.lstrip().startswith(("+", "|")):
            self.last_output = line.strip()
        match = _ANALYSIS_TIME.search(line)
        if match:
            with contextlib.suppress(ValueError):
                self.analysis_time = float(match.group(1))
        return True

    def _changed(self) -> None:
        self.revision += 1
        for callback in tuple(self._listeners):
            # A broken observer must not break the solver process.
            with contextlib.suppress(Exception):
                callback(self)


def format_duration(seconds: float) -> str:
    """Format an elapsed duration for the status panel."""

    if seconds < 60:
        return f"{seconds:.1f} s"
    minutes, remainder = divmod(int(seconds), 60)
    hours, minutes = divmod(minutes, 60)
    if hours:
        return f"{hours:d}:{minutes:02d}:{remainder:02d}"
    return f"{minutes:d}:{remainder:02d}"


_STATUSES: dict[tuple[str, str], BackendStatus] = {}
_CURRENT: BackendStatus | None = None
_LISTENERS: list[Callable[[BackendStatus], None]] = []


def _solver_key(solver) -> tuple[str, str]:
    document = getattr(solver, "Document", None)
    document_name = getattr(document, "Name", "") if document is not None else ""
    return (str(document_name), str(getattr(solver, "Name", "")))


def _broadcast(status: BackendStatus) -> None:
    for callback in tuple(_LISTENERS):
        with contextlib.suppress(Exception):
            callback(status)


def for_solver(solver) -> BackendStatus:
    """Return the persistent status record for *solver* and make it current."""

    global _CURRENT

    key = _solver_key(solver)
    status = _STATUSES.get(key)
    if status is None:
        status = BackendStatus(key)
        status.subscribe(_broadcast)
        _STATUSES[key] = status
    status.solver = solver
    _CURRENT = status
    _broadcast(status)
    return status


def current() -> BackendStatus | None:
    """Return the most recently used status record, if there is one."""

    return _CURRENT


def all_statuses() -> list[BackendStatus]:
    return list(_STATUSES.values())


def subscribe(callback: Callable[[BackendStatus], None]) -> None:
    """Subscribe to status changes of the current and all future runs."""

    if callback not in _LISTENERS:
        _LISTENERS.append(callback)
    if _CURRENT is not None:
        with contextlib.suppress(Exception):
            callback(_CURRENT)


def unsubscribe(callback: Callable[[BackendStatus], None]) -> None:
    if callback in _LISTENERS:
        _LISTENERS.remove(callback)


def describe_backend(solver=None) -> str:
    """Return a human readable report about the configured executable."""

    info = probe_solver(solver)
    lines = [f"suanPan backend: {info.label}"]
    if info.path:
        lines.append(f"  Executable: {info.path}")
    if info.version:
        lines.append(f"  Version: {info.version}")
    if info.available:
        lines.append(f"  VTK results: {'yes' if info.vtk else 'no'}")
    if info.detail:
        lines.append(f"  Detail: {info.detail}")
    return "\n".join(lines)


def reset() -> None:
    """Clear all status records and listeners; intended for tests."""

    global _CURRENT

    _STATUSES.clear()
    _CURRENT = None
    _LISTENERS.clear()
    _PROBE_CACHE.clear()
