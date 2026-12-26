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

"""Run suanPan through ``QProcess`` so FreeCAD stays responsive.

FreeCAD's ``femsolver.run.Machine`` executes the solver in a worker thread
while the GUI thread blocks in ``join()``.  Any document access from that
worker (a recompute, a result object, a view provider) then waits forever for
the blocked GUI thread.  Running the solver as a Qt process keeps every
document operation on the main thread and only offloads the process wait to
the event loop, which is what the FreeCAD 26.3 solver tools do.
"""

from __future__ import annotations

import codecs
import shlex
import tempfile
from pathlib import Path

import FreeCAD
from femsolver import settings
from PySide import QtCore

from . import status as backend_status
from . import tasks
from .constants import LOG_FILE_NAME
from .errors import PluginError


def _clean_output(text: str) -> str:
    """Remove terminal escapes and normalise line endings for logs/status."""

    text = backend_status.strip_ansi(text)
    return text.replace("\r\n", "\n").replace("\r", "\n")


class SuanPanRunner:
    """Prepare, execute and post-process one suanPan analysis."""

    def __init__(self, solver, directory):
        self.solver = solver
        self.analysis = solver.getParentGroup()
        self.key = (solver.Document.Name, solver.Name)
        self.directory = Path(directory)
        self.done = False
        self.ok = False
        self.error: str | None = None
        self._buffer = b""
        self._decoder = codecs.getincrementaldecoder("utf-8")("replace")
        self._decoder_finished = False
        self._binary: Path | None = None
        self._cancelled = False
        self.status = backend_status.for_solver(solver)
        self.process = QtCore.QProcess()
        self.process.setProcessChannelMode(QtCore.QProcess.ProcessChannelMode.MergedChannels)
        self.process.readyRead.connect(self._collect)
        self.process.finished.connect(self._finished)
        self.process.errorOccurred.connect(self._process_error)

    def prepare(self):
        self.status.begin(working_directory=str(self.directory))
        backend = backend_status.probe_solver(self.solver)
        self.status.set_backend(backend)
        errors = tasks.validate(self.analysis, self.solver)
        if errors:
            raise PluginError("\n".join(errors))
        if not backend.available:
            raise PluginError(backend.detail or "The suanPan executable could not be found.")
        self._binary = Path(backend.path)

        self.input_path = tasks.prepare_input(self.analysis, self.solver, self.directory)
        self.status.set_input(self.input_path)

    def compute(self):
        if self._binary is None:
            raise PluginError("The suanPan executable could not be found.")
        arguments = ["-nu", "-nc", "-f", self.input_path.name]
        command = shlex.join([str(self._binary), *arguments])
        self.status.set_command(command)
        self.process.setWorkingDirectory(str(self.directory))
        self.process.start(str(self._binary), arguments)
        if not self.process.waitForStarted(10000):
            raise PluginError(f"Could not start suanPan: {self.process.errorString()}")
        if not self.done:
            self.status.started(self.process.processId(), command)

    def _collect(self, final: bool = False):
        chunk = bytes(self.process.readAll())
        if chunk:
            self._buffer += chunk
        if self._decoder_finished:
            return
        text = self._decoder.decode(chunk, final=final)
        if final:
            self._decoder_finished = True
        if text:
            self.status.append_output(text)

    def _process_error(self, error):
        if self.done or self._cancelled:
            return
        self.status.set_message(f"Process error: {self.process.errorString()}")

    def cancel(self) -> bool:
        """Stop the running suanPan process and mark the run as cancelled."""

        if self.done or self._cancelled:
            return False
        self._cancelled = True
        if self.process.state() != QtCore.QProcess.ProcessState.NotRunning:
            self.status.cancel()
            self.process.kill()
        else:
            self._collect(final=True)
            self.done = True
            _ACTIVE.discard(self)
            self._write_log()
            self.status.cancel()
            _busy(False)
        return True

    def _output(self) -> str:
        self._collect()
        return _clean_output(self._buffer.decode("utf-8", "replace"))

    def _write_log(self) -> str:
        output = self._output()
        try:
            (self.directory / LOG_FILE_NAME).write_text(output, encoding="utf-8", newline="\n")
        except OSError as error:
            FreeCAD.Console.PrintWarning(f"Could not write {LOG_FILE_NAME}: {error}\n")
        return output

    def _finished(self, code, status):
        if self.done:
            return
        self.done = True
        _ACTIVE.discard(self)
        self._collect(final=True)

        if self._cancelled:
            self._write_log()
            self.ok = False
            self.error = None
            self.status.set_message("The suanPan analysis was cancelled.")
            _busy(False)
            FreeCAD.Console.PrintWarning("suanPan run cancelled.\n")
            return

        try:
            self._process_output(code, status)
            self.solver.Document.recompute()
        except Exception as error:
            self.error = f"Failed to process the suanPan run: {error}"

        self.ok = self.error is None
        if self.error is None:
            self.status.completed(exit_code=code)
        else:
            self.status.fail(self.error, exit_code=code)
        _busy(False)
        if self.error is not None:
            _report(self.error)

    def _process_output(self, code, status):
        output = self._write_log()
        errors = [line for line in output.splitlines() if "[ERROR]" in line or "[FATAL]" in line]
        for line in errors:
            FreeCAD.Console.PrintError(line + "\n")

        if status != QtCore.QProcess.ExitStatus.NormalExit or code != 0:
            self.error = f"suanPan exited with code {code}."
        elif errors:
            self.error = "suanPan reported errors; see suanpan.log."
        if self.error is None:
            self.status.set_message("Importing suanPan results into FreeCAD.")
            try:
                tasks.import_results(self.analysis, self.solver, self.directory)
            except Exception as error:
                self.error = f"Failed to import suanPan results: {error}"


_ACTIVE: set[SuanPanRunner] = set()
_BUSY_COUNT = 0
_CURSOR = False


def is_running(solver) -> bool:
    """Return whether *solver* currently has an active suanPan process."""

    key = (solver.Document.Name, solver.Name)
    return any(runner.key == key and not runner.done for runner in _ACTIVE)


def cancel_solver(solver=None) -> bool:
    """Cancel the active run for *solver*, or every active run if omitted."""

    cancelled = False
    for runner in tuple(_ACTIVE):
        if solver is None or runner.key == (solver.Document.Name, solver.Name):
            cancelled = runner.cancel() or cancelled
    return cancelled


def _show_status_panel() -> None:
    if not FreeCAD.GuiUp:
        return
    try:
        from . import statusgui

        statusgui.show_status_panel()
    except Exception as error:
        FreeCAD.Console.PrintWarning(f"Could not show the suanPan status panel: {error}\n")


def run_solver(solver, working_dir=None, blocking=False) -> bool:
    """Prepare and run *solver*, blocking only inside headless sessions.

    In the GUI the call returns as soon as suanPan has started; results are
    imported from the ``finished`` signal.  ``blocking`` forces the call to
    wait for the solver, which is also implied when ``FreeCAD.GuiUp`` is false.
    """

    _show_status_panel()
    if is_running(solver):
        FreeCAD.Console.PrintWarning("suanPan is already running for this solver.\n")
        return False

    runner = None
    _busy(True)
    try:
        runner = SuanPanRunner(solver, working_directory(solver, working_dir))
        _ACTIVE.add(runner)
        runner.prepare()
        runner.compute()
    except Exception as error:
        if runner is not None:
            runner.done = True
            _ACTIVE.discard(runner)
            if runner.process.state() != QtCore.QProcess.ProcessState.NotRunning:
                runner.process.kill()
            runner.status.fail(str(error))
        else:
            backend_status.for_solver(solver).fail(str(error))
        _busy(False)
        _report(str(error))
        return False

    if blocking or not FreeCAD.GuiUp:
        runner.process.waitForFinished(-1)
        return runner.ok
    return runner.ok if runner.done else True


def working_directory(solver, path=None) -> Path:
    """Resolve the solver directory from the argument, the object or FEM prefs."""

    if path:
        directory = Path(path).expanduser()
    elif getattr(solver, "WorkingDirectory", ""):
        directory = Path(solver.WorkingDirectory).expanduser()
    else:
        preference = FreeCAD.ParamGet("User parameter:BaseApp/Preferences/Mod/Fem/General")
        location = settings.get_dir_setting()
        if location == settings.DirSetting.BESIDE and solver.Document.FileName:
            directory = Path(solver.Document.FileName).with_suffix("") / solver.Label
        elif location == settings.DirSetting.CUSTOM:
            base = preference.GetString("CustomDirectoryPath") or FreeCAD.ConfigGet("UserHomePath")
            directory = Path(base).expanduser() / f"{solver.Document.Name}-{solver.Label}"
        else:
            directory = Path(tempfile.mkdtemp(prefix="fem"))

    directory.mkdir(parents=True, exist_ok=True)
    if hasattr(solver, "WorkingDirectory"):
        solver.WorkingDirectory = str(directory)
    return directory


def _busy(active: bool) -> None:
    global _BUSY_COUNT, _CURSOR

    if not FreeCAD.GuiUp:
        return
    from PySide import QtWidgets

    if active:
        _BUSY_COUNT += 1
    else:
        _BUSY_COUNT = max(0, _BUSY_COUNT - 1)

    if _BUSY_COUNT > 0 and not _CURSOR:
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        _CURSOR = True
    elif _BUSY_COUNT == 0 and _CURSOR:
        QtWidgets.QApplication.restoreOverrideCursor()
        _CURSOR = False


def _report(message: str) -> None:
    message = message.rstrip()
    FreeCAD.Console.PrintError(f"{message}\n")
    if FreeCAD.GuiUp:
        import FreeCADGui
        from PySide import QtWidgets

        QtWidgets.QMessageBox.critical(FreeCADGui.getMainWindow(), "suanPan", message)


def install() -> None:
    """Route FreeCAD's generic Run command through the tools runner.

    ``femsolver.run.run_fem_solver`` dispatches only the built-in solvers to a
    non-blocking tool and sends everything else through the legacy ``Machine``
    thread.  Wrapping the function keeps the FEM menu and the suanPan command on
    the same, GUI-safe path without affecting other solvers.
    """

    from femsolver import run

    original = run.run_fem_solver
    if getattr(original, "_suanpan_runner", False):
        return

    def run_fem_solver(*args, **kwargs):
        from .solver import Proxy

        solver = args[0] if args else kwargs.get("solver")
        if getattr(getattr(solver, "Proxy", None), "Type", None) == Proxy.Type:
            return run_solver(*args, **kwargs)
        return original(*args, **kwargs)

    run_fem_solver._suanpan_runner = True
    run.run_fem_solver = run_fem_solver
