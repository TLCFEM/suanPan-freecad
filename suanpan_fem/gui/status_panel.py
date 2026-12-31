"""Dockable run-status panel driven by the host-independent status model."""

from __future__ import annotations

from pathlib import Path

import FreeCADGui
from PySide6 import QtCore, QtGui, QtWidgets

from ..adapters.freecad.extract import ExtractionError
from ..adapters.freecad.hostrun import start_run
from ..application.runner import RunSession
from ..framework.diagnostics import Diagnostic, DiagnosticError, Severity
from ..framework.execution.protocol import BackendStatus, RunState

__all__ = ["StatusPanel"]

_STATE_TEXT = {
    RunState.IDLE: "Idle",
    RunState.PREPARING: "Preparing",
    RunState.RUNNING: "Running",
    RunState.COLLECTING: "Collecting results",
    RunState.MAPPING: "Mapping results",
    RunState.PUBLISHING: "Publishing results",
    RunState.COMPLETED: "Completed",
    RunState.FAILED: "Failed",
    RunState.CANCELLED: "Cancelled",
}

_SEVERITY_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1


class StatusPanel(QtWidgets.QDockWidget):
    """Show live suanPan status, output, and diagnostics.

    The panel owns at most one active :class:`RunSession` and polls it from a Qt timer on the
    host thread. Solver output is decoded incrementally and terminal control sequences are
    removed before display.
    """

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__("suanPan status", parent)
        self.setObjectName("SuanPanStatusPanel")
        self.setAllowedAreas(
            QtCore.Qt.DockWidgetArea.BottomDockWidgetArea
            | QtCore.Qt.DockWidgetArea.RightDockWidgetArea
        )
        self._session: RunSession | None = None
        self._document: object | None = None
        self._seen_sequence = 0
        self._shown_diagnostics: set[Diagnostic] = set()
        self._log_path: Path | None = None

        self._build()
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._tick)
        self._render(BackendStatus(state=RunState.IDLE))

    # ---------------------------------------------------------------------------------------------
    # construction

    def _build(self) -> None:
        body = QtWidgets.QWidget(self)
        layout = QtWidgets.QVBoxLayout(body)
        layout.setContentsMargins(6, 6, 6, 6)
        layout.setSpacing(4)

        header = QtWidgets.QHBoxLayout()
        self._state_label = QtWidgets.QLabel("Idle", body)
        font = self._state_label.font()
        font.setBold(True)
        self._state_label.setFont(font)
        header.addWidget(self._state_label)
        header.addStretch(1)
        self._cancel_button = QtWidgets.QPushButton("Cancel", body)
        self._cancel_button.setEnabled(False)
        self._cancel_button.clicked.connect(self.cancel)
        header.addWidget(self._cancel_button)
        self._log_button = QtWidgets.QPushButton("Open log", body)
        self._log_button.setEnabled(False)
        self._log_button.clicked.connect(self._open_log)
        header.addWidget(self._log_button)
        layout.addLayout(header)

        self._detail_label = QtWidgets.QLabel("No run started", body)
        self._detail_label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self._detail_label.setWordWrap(True)
        layout.addWidget(self._detail_label)

        self._output = QtWidgets.QPlainTextEdit(body)
        self._output.setReadOnly(True)
        self._output.setMaximumBlockCount(5000)
        self._output.setLineWrapMode(QtWidgets.QPlainTextEdit.LineWrapMode.NoWrap)
        font = QtGui.QFontDatabase.systemFont(QtGui.QFontDatabase.SystemFont.FixedFont)
        self._output.setFont(font)
        layout.addWidget(self._output, 6)

        self._diagnostics = QtWidgets.QListWidget(body)
        self._diagnostics.setAlternatingRowColors(True)
        self._diagnostics.setMaximumHeight(140)
        self._diagnostics.itemDoubleClicked.connect(self._select_origin)
        layout.addWidget(self._diagnostics, 1)
        self.setWidget(body)

    # ---------------------------------------------------------------------------------------------
    # public API

    @classmethod
    def show_panel(cls) -> StatusPanel:
        """Return the existing panel or create and dock a new one."""
        window = FreeCADGui.getMainWindow()
        panel = window.findChild(StatusPanel)
        if panel is None:
            panel = cls(window)
            window.addDockWidget(QtCore.Qt.DockWidgetArea.RightDockWidgetArea, panel)
        panel.show()
        panel.raise_()
        return panel

    @property
    def busy(self) -> bool:
        """Return whether a run is currently executing."""
        return self._session is not None and not self._session.finished

    def start(
        self,
        document: object,
        analysis: object,
        *,
        executable: str | None = None,
        parent_directory: str | Path | None = None,
    ) -> bool:
        """Extract, compile, and start a run for *analysis*; return success."""
        if self.busy:
            self._append_output("[suanPan] a run is already in progress\n")
            return False
        self._reset_view()
        self._document = document
        try:
            host_run = start_run(
                document,
                analysis,
                executable=executable,
                parent_directory=parent_directory,
            )
        except (ExtractionError, DiagnosticError) as error:
            diagnostics = tuple(getattr(error, "diagnostics", ()))
            self._show_problem(str(error))
            self._show_diagnostics(diagnostics)
            return False
        except Exception as error:
            self._show_problem(f"could not start the suanPan run: {error}")
            return False

        self._session = host_run.session
        self._show_diagnostics(host_run.diagnostics)
        self._state_label.setText("Running")
        self._cancel_button.setEnabled(True)
        self._timer.start()
        return True

    def cancel(self) -> None:
        """Cancel the active solver process, if any."""
        session = self._session
        if session is None or session.finished:
            return
        self._cancel_button.setEnabled(False)
        self._append_output("\n[suanPan] cancelling the solver process\n")
        session.request_cancel()

    def attach(self, session: RunSession) -> None:
        """Observe an already started session, for example from a scripted run."""
        if self.busy:
            raise RuntimeError("the status panel is already observing a run")
        self._reset_view()
        self._session = session
        self._cancel_button.setEnabled(not session.finished and not session.handle.cancelled)
        self._tick()
        if self.busy:
            self._timer.start()

    def report(
        self,
        diagnostics: tuple[Diagnostic, ...] | list[Diagnostic],
        *,
        summary: str | None = None,
    ) -> None:
        """Show diagnostics produced outside a run session, such as a detached import."""
        self._show_diagnostics(tuple(diagnostics))
        if summary:
            self._append_output(f"[suanPan] {summary}\n")

    # ---------------------------------------------------------------------------------------------
    # polling

    def _tick(self) -> None:
        session = self._session
        if session is None:
            self._timer.stop()
            return
        session.poll()
        self._render(session.status)
        if session.finished:
            self._finish()

    def _finish(self) -> None:
        session = self._session
        self._timer.stop()
        self._cancel_button.setEnabled(False)
        if session is None:
            return
        status = session.status
        self._render(status)
        outcome = session.outcome
        if outcome is not None:
            self._show_diagnostics(outcome.diagnostics)
            if outcome.published is not None:
                name = getattr(outcome.published, "Label", None) or getattr(
                    outcome.published, "Name", "results"
                )
                self._append_output(f"\n[suanPan] published result object {name!r}\n")
        self._session = None

    def _render(self, status: BackendStatus) -> None:
        self._state_label.setText(_STATE_TEXT.get(status.state, str(status.state)))
        details = [f"State: {_STATE_TEXT.get(status.state, str(status.state))}"]
        if status.executable:
            version = f" {status.version}" if status.version else ""
            details.append(f"suanPan{version}: {status.executable}")
        if status.capabilities is not None and not status.capabilities.vtk:
            details.append("Warning: this build does not report VTK support")
        if status.run_directory:
            details.append(f"Run directory: {status.run_directory}")
        if status.command_line:
            details.append("Command: " + " ".join(status.command_line))
        if status.process_id is not None:
            details.append(f"Process: {status.process_id}")
        if status.elapsed:
            details.append(f"Elapsed: {status.elapsed:.2f} s")
        if status.analysis_time is not None:
            details.append(f"Analysis time: {status.analysis_time:g}")
        self._detail_label.setText("\n".join(details))
        self._log_path = (
            None if not status.run_directory else Path(status.run_directory) / "solver.log"
        )
        self._log_button.setEnabled(self._log_path is not None)

        if status.log_sequence < self._seen_sequence:
            self._output.clear()
            self._seen_sequence = 0
        fresh = status.log_since(self._seen_sequence)
        missed = status.log_sequence - self._seen_sequence - len(fresh)
        if missed > 0:
            self._append_output(f"[suanPan] {missed} earlier log line(s) not shown\n")
        for line in fresh:
            self._append_output(line + "\n")
        self._seen_sequence = status.log_sequence
        self._show_diagnostics(status.diagnostics)

    # ---------------------------------------------------------------------------------------------
    # presentation helpers

    def _reset_view(self) -> None:
        self._output.clear()
        self._diagnostics.clear()
        self._seen_sequence = 0
        self._shown_diagnostics.clear()
        self._document = None
        self._log_path = None
        self._log_button.setEnabled(False)
        self._cancel_button.setEnabled(False)
        self._detail_label.clear()
        self._state_label.setText("Preparing")

    def _append_output(self, text: str) -> None:
        self._output.moveCursor(QtGui.QTextCursor.MoveOperation.End)
        self._output.insertPlainText(text)
        self._output.moveCursor(QtGui.QTextCursor.MoveOperation.End)

    def _show_problem(self, message: str) -> None:
        self._state_label.setText(_STATE_TEXT[RunState.FAILED])
        self._append_output(f"[suanPan] {message}\n")
        item = QtWidgets.QListWidgetItem(f"[error] {message}")
        item.setForeground(QtGui.QBrush(QtGui.QColor("#c0392b")))
        self._diagnostics.addItem(item)

    def _show_diagnostics(self, diagnostics: tuple[Diagnostic, ...]) -> None:
        for diagnostic in diagnostics:
            if diagnostic in self._shown_diagnostics:
                continue
            self._shown_diagnostics.add(diagnostic)
            item = QtWidgets.QListWidgetItem(diagnostic.render())
            color = {
                Severity.ERROR: "#c0392b",
                Severity.WARNING: "#b9770e",
                Severity.INFO: "#2471a3",
            }[diagnostic.severity]
            item.setForeground(QtGui.QBrush(QtGui.QColor(color)))
            origin = diagnostic.origin
            if origin is not None:
                item.setData(QtCore.Qt.ItemDataRole.UserRole, origin.object_id)
                item.setToolTip(f"{origin.describe()}\nClick to select the source object")
            else:
                item.setData(QtCore.Qt.ItemDataRole.UserRole, None)
            self._diagnostics.addItem(item)

    def _select_origin(self, item: QtWidgets.QListWidgetItem) -> None:
        object_id = item.data(QtCore.Qt.ItemDataRole.UserRole)
        document = self._document
        if object_id is None or document is None:
            return
        selected = [obj for obj in getattr(document, "Objects", ()) if object_id == obj.ID]
        if not selected:
            return
        FreeCADGui.Selection.clearSelection()
        FreeCADGui.Selection.addSelection(selected[0])
        view = FreeCADGui.ActiveDocument
        if view is not None and view.ActiveView is not None:
            view.ActiveView.fitAll()

    def _open_log(self) -> None:
        log = self._log_path
        if log is None:
            return
        if log.is_file():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(log)))
        else:
            QtWidgets.QMessageBox.information(self, "suanPan", f"No solver log at {log}")
