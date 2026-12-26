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

"""Dockable running-status panel for the suanPan backend."""

from __future__ import annotations

import FreeCAD
import FreeCADGui
from PySide import QtCore, QtGui, QtWidgets

from . import status as backend_status

_DOCK: QtWidgets.QDockWidget | None = None
_STATUS_COLORS = {
    backend_status.State.IDLE: "#606060",
    backend_status.State.PREPARING: "#b26a00",
    backend_status.State.RUNNING: "#1565c0",
    backend_status.State.COMPLETED: "#2e7d32",
    backend_status.State.FAILED: "#c62828",
    backend_status.State.CANCELLED: "#606060",
}


def _monospace_font() -> QtGui.QFont:
    """Return the platform fixed-width font used for console output."""

    try:
        font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
    except AttributeError:  # Qt 5 / PySide 2
        font = QtGui.QFont("monospace")
    font.setStyleHint(QtGui.QFont.StyleHint.Monospace)
    return font


class StatusPanel(QtWidgets.QWidget):
    """Read-only panel showing the configured executable and the active run."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._status: backend_status.BackendStatus | None = None
        self._info: backend_status.BackendInfo | None = None
        self._log_text = ""
        self._build()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(500)
        self._timer.timeout.connect(self._tick)
        self._status_callback = self._on_status
        self.destroyed.connect(self._cleanup)
        self.refresh_backend()
        backend_status.subscribe(self._status_callback)

    def _cleanup(self, *_args):
        backend_status.unsubscribe(self._status_callback)

    def _build(self):
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(6)

        heading = QtWidgets.QLabel("suanPan backend")
        font = heading.font()
        font.setBold(True)
        heading.setFont(font)
        layout.addWidget(heading)

        self.state_label = QtWidgets.QLabel("Idle")
        state_font = self.state_label.font()
        state_font.setBold(True)
        self.state_label.setFont(state_font)
        layout.addWidget(self.state_label)

        self.progress = QtWidgets.QProgressBar()
        self.progress.setRange(0, 1)
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        layout.addWidget(self.progress)

        form = QtWidgets.QFormLayout()
        form.setLabelAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        form.setRowWrapPolicy(QtWidgets.QFormLayout.RowWrapPolicy.WrapLongRows)
        self._values: dict[str, QtWidgets.QLabel] = {}
        for key, title in (
            ("backend", "Executable"),
            ("version", "Version"),
            ("vtk", "VTK results"),
            ("solver", "Solver"),
            ("directory", "Working directory"),
            ("input", "Input deck"),
            ("command", "Command"),
            ("pid", "PID"),
            ("elapsed", "Elapsed"),
            ("analysis_time", "Analysis time"),
            ("exit", "Exit code"),
            ("message", "Message"),
            ("last_output", "Last output"),
        ):
            value = QtWidgets.QLabel("—")
            value.setWordWrap(True)
            value.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            self._values[key] = value
            form.addRow(f"{title}:", value)
        layout.addLayout(form)

        buttons = QtWidgets.QHBoxLayout()
        self.refresh_button = QtWidgets.QPushButton("Refresh backend")
        self.refresh_button.setToolTip("Locate the suanPan executable and query its version")
        self.refresh_button.clicked.connect(self.refresh_backend)
        buttons.addWidget(self.refresh_button)

        self.log_button = QtWidgets.QPushButton("Open log")
        self.log_button.setToolTip("Open suanpan.log from the current working directory")
        self.log_button.clicked.connect(self._open_log)
        buttons.addWidget(self.log_button)

        self.cancel_button = QtWidgets.QPushButton("Cancel run")
        self.cancel_button.setToolTip("Stop the running suanPan process")
        self.cancel_button.clicked.connect(self._cancel_run)
        self.cancel_button.setEnabled(False)
        buttons.addWidget(self.cancel_button)
        layout.addLayout(buttons)

        log_label = QtWidgets.QLabel("Output")
        layout.addWidget(log_label)
        self.log_view = QtWidgets.QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        self.log_view.document().setMaximumBlockCount(2000)
        self.log_view.setFont(_monospace_font())
        layout.addWidget(self.log_view, 1)

        self.setMinimumWidth(320)
        self._update_log_button()

    def refresh_backend(self):
        """Probe the executable again and update the backend rows."""

        status = self._status if self._status is not None else backend_status.current()
        solver = getattr(status, "solver", None) if status is not None else None
        self._info = backend_status.probe_solver(solver)
        if status is not None:
            status.set_backend(self._info)
        else:
            self._render()

    def _on_status(self, status):
        self._status = status
        self._render()

    def _render(self):
        status = self._status
        if status is None:
            self.state_label.setText(backend_status.State.IDLE.label)
            self.state_label.setStyleSheet(
                f"font-weight: bold; color: {_STATUS_COLORS[backend_status.State.IDLE]};"
            )
            self.progress.setRange(0, 1)
            self.progress.setValue(0)
            self._render_backend()
            for key in (
                "solver",
                "directory",
                "input",
                "command",
                "pid",
                "analysis_time",
                "exit",
                "last_output",
            ):
                self._values[key].setText("—")
            self._values["elapsed"].setText("0.0 s")
            self._values["message"].setText("No suanPan analysis has run yet.")
            self._set_log("")
            self._timer.stop()
            self.cancel_button.setEnabled(False)
            self._update_log_button()
            return

        state = status.state
        self.state_label.setText(state.label)
        self.state_label.setStyleSheet(
            f"font-weight: bold; color: {_STATUS_COLORS.get(state, '#606060')};"
        )
        if state.active:
            self.progress.setRange(0, 0)
            self._timer.start()
        else:
            self.progress.setRange(0, 1)
            self.progress.setValue(1 if state is backend_status.State.COMPLETED else 0)
            self._timer.stop()

        self._values["backend"].setText(status.binary or "Not found")
        self._values["backend"].setToolTip(status.backend_detail or status.binary or "")
        self._values["version"].setText(status.version or "unknown")
        if status.backend_available:
            self._values["vtk"].setText("yes" if status.vtk else "no")
        else:
            self._values["vtk"].setText("—")
        self._values["solver"].setText(status.key[1] if status.key else "—")
        self._values["directory"].setText(status.working_directory or "—")
        self._values["directory"].setToolTip(status.working_directory)
        self._values["input"].setText(status.input_path or "—")
        self._values["input"].setToolTip(status.input_path)
        self._values["command"].setText(status.command or "—")
        self._values["command"].setToolTip(status.command)
        self._values["pid"].setText(str(status.pid) if status.pid else "—")
        self._values["elapsed"].setText(backend_status.format_duration(status.elapsed))
        self._values["analysis_time"].setText(
            "—" if status.analysis_time is None else f"{status.analysis_time:g}"
        )
        self._values["exit"].setText("—" if status.exit_code is None else str(status.exit_code))
        message = status.message or "—"
        if status.error:
            message = f"{message}\n{status.error}"
        self._values["message"].setText(message)
        self._values["message"].setToolTip(status.error)
        self._values["last_output"].setText(status.last_output or "—")
        self._set_log(status.output)
        self._update_cancel_button(status)
        self._update_log_button()

    def _render_backend(self):
        info = self._info
        if info is None:
            self._values["backend"].setText("Not found")
            self._values["version"].setText("unknown")
            self._values["vtk"].setText("no")
            return
        self._values["backend"].setText(info.path or "Not found")
        self._values["backend"].setToolTip(info.detail or info.path)
        self._values["version"].setText(info.version or "unknown")
        if info.available:
            self._values["vtk"].setText("yes" if info.vtk else "no")
        else:
            self._values["vtk"].setText("—")

    def _tick(self):
        if self._status is None:
            self._timer.stop()
            return
        self._values["elapsed"].setText(backend_status.format_duration(self._status.elapsed))
        if not self._status.active:
            self._timer.stop()

    def _set_log(self, text):
        if text == self._log_text:
            return
        self._log_text = text
        self.log_view.setPlainText(text)
        scrollbar = self.log_view.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def _update_log_button(self):
        path = self._status.log_path if self._status is not None else None
        self.log_button.setEnabled(path is not None and path.is_file())
        self.log_button.setToolTip(
            f"Open {path}" if path is not None else "No suanpan.log is available yet"
        )

    def _update_cancel_button(self, status):
        enabled = False
        if status is not None and status.active:
            try:
                from . import runner

                enabled = runner.is_running(status.solver)
            except Exception:
                enabled = False
        self.cancel_button.setEnabled(enabled)

    def _cancel_run(self):
        if self._status is None:
            return
        try:
            from . import runner

            runner.cancel_solver(self._status.solver)
        except Exception as error:
            self._status.set_message(f"Could not cancel suanPan: {error}")

    def _open_log(self):
        if self._status is None:
            return
        path = self._status.log_path
        if path is None or not path.is_file():
            return
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))


def show_status_panel(toggle: bool = False):
    """Create and show the suanPan status dock, optionally toggling it."""

    global _DOCK

    main_window = FreeCADGui.getMainWindow()
    if main_window is None:
        return None

    if _DOCK is None or _DOCK.parent() is None:
        _DOCK = QtWidgets.QDockWidget("suanPan Status", main_window)
        _DOCK.setObjectName("suanPanStatusDock")
        _DOCK.setWidget(StatusPanel(_DOCK))
        main_window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, _DOCK)

    if toggle and _DOCK.isVisible():
        _DOCK.hide()
        return _DOCK
    _DOCK.show()
    _DOCK.raise_()
    return _DOCK


def _status_bar(status):
    if not FreeCAD.GuiUp:
        return
    main_window = FreeCADGui.getMainWindow()
    if main_window is None:
        return
    bar = main_window.statusBar()
    if bar is None:
        return
    if status.state.active:
        bar.showMessage(f"suanPan: {status.state.label}…", 0)
    elif status.state is backend_status.State.COMPLETED:
        bar.showMessage(f"suanPan: completed in {status.elapsed:.2f} s", 5000)
    elif status.state is backend_status.State.FAILED:
        detail = status.error or status.message or "see the suanPan status panel"
        bar.showMessage(f"suanPan: failed – {detail}", 10000)
    elif status.state is backend_status.State.CANCELLED:
        bar.showMessage("suanPan: cancelled", 5000)


def register():
    if not FreeCAD.GuiUp:
        return
    backend_status.subscribe(_status_bar)
