"""suanPan process backend built on the shared execution protocol."""

from __future__ import annotations

import subprocess
import threading
import time

from ...framework.execution.protocol import (
    BackendCapabilities,
    OutputInventory,
    PreparedRun,
    RunCallbacks,
    RunHandle,
    RunState,
    RunWorkspace,
)
from ...framework.model import CompilationResult
from .discovery import ProbeError, find_executable, probe_executable
from .inventory import collect_outputs
from .log import strip_terminal_sequences
from .writer import mark_inventory, update_manifest, write_prepared_run

__all__ = ["BackendError", "SuanPanBackend"]


class BackendError(RuntimeError):
    """Raised when the backend cannot prepare or execute a run."""


class SuanPanBackend:
    """Prepare and execute suanPan runs through its command-line interface."""

    def __init__(self, executable: str | None = None) -> None:
        self._requested = executable
        self._capabilities: BackendCapabilities | None = None
        self._lock = threading.Lock()

    @property
    def executable(self) -> str | None:
        """Return the executable that has been resolved, if any."""
        return None if self._capabilities is None else self._capabilities.executable

    def inspect(self) -> BackendCapabilities:
        """Resolve and probe the configured executable once."""
        with self._lock:
            if self._capabilities is not None:
                return self._capabilities
            executable = find_executable(self._requested)
            if executable is None:
                raise BackendError(
                    "no suanPan executable found; set SUANPAN_EXECUTABLE or the solver's "
                    "Executable property"
                )
            try:
                capabilities = probe_executable(executable)
            except ProbeError as error:
                raise BackendError(str(error)) from error
            self._capabilities = capabilities
            return capabilities

    def prepare(self, compilation: CompilationResult, workspace: RunWorkspace) -> PreparedRun:
        """Write the deck and manifest and return a prepared run."""
        capabilities = self.inspect()
        if not capabilities.vtk:
            raise BackendError(
                f"suanPan {capabilities.version} was not built with VTK support; "
                "a VTK-enabled executable is required"
            )
        return write_prepared_run(
            workspace,
            compilation,
            capabilities.executable,
            capabilities,
        )

    def start(self, prepared: PreparedRun, callbacks: RunCallbacks) -> RunHandle:
        """Start the solver process and stream its output to the run log."""
        handle = RunHandle(
            workspace=prepared.workspace,
            command_line=prepared.command_line,
            prepared=prepared,
        )
        callbacks.state(RunState.RUNNING)
        try:
            process = subprocess.Popen(
                list(prepared.command_line),
                cwd=str(prepared.workspace.directory),
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                encoding="utf-8",
                errors="replace",
            )
        except OSError as error:
            callbacks.state(RunState.FAILED)
            raise BackendError(f"could not start suanPan: {error}") from error
        handle.process = process
        reader = threading.Thread(
            target=_pump_output,
            args=(process, handle, callbacks),
            name="suanpan-output",
            daemon=True,
        )
        handle.reader = reader
        reader.start()
        return handle

    def wait(self, handle: RunHandle) -> int:
        """Wait for the process to finish and return its exit code."""
        process = handle.process
        if process is None:
            return -1
        assert isinstance(process, subprocess.Popen)
        code = process.wait()
        reader = handle.reader
        if isinstance(reader, threading.Thread):
            reader.join(timeout=5.0)
            if reader.is_alive():
                handle.output_error = "solver output stream did not close"
        handle.exit_code = code
        return code

    def request_cancel(self, handle: RunHandle) -> None:
        """Ask the process to stop without waiting for it to exit.

        The GUI polls the handle from its timer, so blocking here would freeze the
        application for the process' shutdown time. :meth:`force_cancel` escalates when
        the process does not exit within the runner's grace period.
        """
        process = handle.process
        if process is None:
            return
        assert isinstance(process, subprocess.Popen)
        handle.cancelled = True
        if handle.cancel_requested is None:
            handle.cancel_requested = time.monotonic()
        if process.poll() is None:
            process.terminate()

    def force_cancel(self, handle: RunHandle) -> None:
        """Kill a process that ignored the termination request."""
        process = handle.process
        if process is None:
            return
        assert isinstance(process, subprocess.Popen)
        if process.poll() is None:
            process.kill()

    def cancel(self, handle: RunHandle) -> None:
        """Terminate a running process, escalating to a hard kill."""
        self.request_cancel(handle)
        process = handle.process
        if process is None:
            return
        assert isinstance(process, subprocess.Popen)
        if process.poll() is not None:
            return
        try:
            process.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            self.force_cancel(handle)
            process.wait(timeout=5.0)

    def collect_outputs(self, handle: RunHandle) -> OutputInventory:
        """Collect artifacts for a completed handle."""
        if handle.prepared is None:
            raise BackendError("cannot collect outputs for a handle without a prepared run")
        inventory = collect_outputs(
            handle.workspace,
            handle.prepared.compilation,
            handle.exit_code,
        )
        root = inventory.root
        files = [
            str(path.relative_to(root))
            for path in (*inventory.artifacts, *inventory.leaf_files)
            if path.is_file()
        ]
        blocks = [
            {
                "artifact": str(block.artifact.relative_to(root)),
                "name": block.name,
                "dataset": None if block.dataset is None else str(block.dataset.relative_to(root)),
            }
            for block in inventory.blocks
            if block.artifact.is_relative_to(root)
            and (block.dataset is None or block.dataset.is_relative_to(root))
        ]
        unclaimed = [
            str(path.relative_to(root)) for path in inventory.unclaimed if path.is_relative_to(root)
        ]
        if handle.cancelled:
            status = RunState.CANCELLED
        elif inventory.exit_code == 0 and not inventory.missing and not handle.output_error:
            status = RunState.COLLECTING
        else:
            status = RunState.FAILED
        mark_inventory(
            handle.workspace,
            files,
            exit_code=inventory.exit_code,
            status=status,
            blocks=blocks,
            unclaimed=unclaimed,
        )
        return inventory

    def finish(self, handle: RunHandle, state: RunState) -> None:
        """Commit the application outcome after log, result and publication checks."""
        update_manifest(
            handle.workspace,
            completion={"status": state.value, "exit_code": handle.exit_code},
        )

    # ---------------------------------------------------------------------------------------------
    # headless convenience

    def run_blocking(
        self,
        compilation: CompilationResult,
        workspace: RunWorkspace,
        callbacks: RunCallbacks | None = None,
    ) -> tuple[RunHandle, OutputInventory]:
        """Collect raw artifacts synchronously. AnalysisService validates and closes the run."""
        hooks = callbacks or RunCallbacks()
        prepared = self.prepare(compilation, workspace)
        handle = self.start(prepared, hooks)
        code = self.wait(handle)
        if code != 0 and not handle.cancelled:
            hooks.state(RunState.FAILED)
        inventory = self.collect_outputs(handle)
        return handle, inventory


def _pump_output(
    process: subprocess.Popen[str],
    handle: RunHandle,
    callbacks: RunCallbacks,
) -> None:
    stream = process.stdout
    if stream is None:
        handle.output_error = "missing solver output stream"
        return
    with stream:
        try:
            with handle.workspace.log_path.open("x", encoding="utf-8", newline="\n") as log:
                for raw in stream:
                    line = strip_terminal_sequences(raw)
                    log.write(line)
                    log.flush()
                    if handle.output_error is None:
                        try:
                            callbacks.output(line)
                        except Exception as error:
                            handle.output_error = f"output callback failed: {error}"
        except OSError as error:
            handle.output_error = f"could not capture solver output: {error}"
            # Keep draining the pipe even when the filesystem fails. Otherwise
            # the solver can block forever on a full stdout pipe.
            try:
                for _ in stream:
                    pass
            except OSError:
                return


def elapsed_seconds(started: float) -> float:
    """Return elapsed wall time since a monotonic *started* value."""
    return max(0.0, time.monotonic() - started)
