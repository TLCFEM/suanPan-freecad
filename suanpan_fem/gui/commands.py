"""FreeCAD commands that create a suanPan solver and drive analysis runs."""

from __future__ import annotations

from pathlib import Path

import FreeCAD
import FreeCADGui
from PySide6 import QtCore, QtWidgets

from ..adapters.freecad.constraints import create_constraint, is_generic_constraint
from ..adapters.freecad.solver import create as create_solver
from ..application.freecad import (
    analysis_of,
    export_model_input,
    import_run_directory,
    solver_object,
)
from ..application.installation import (
    check_installation,
    discover_executable,
    is_usable_executable,
    select_executable,
)
from ..application.workspace import default_root
from ..framework.diagnostics import Diagnostic, DiagnosticError, Severity
from .status_panel import StatusPanel

__all__ = ["COMMANDS", "register"]

COMMANDS = (
    "SuanPan_CreateSolver",
    "SuanPan_AnalysisSettings",
    "SuanPan_Run",
    "SuanPan_DefineConstraint",
    "SuanPan_EditAmplitude",
    "SuanPan_ExportInput",
    "SuanPan_ImportResults",
    "SuanPan_Cancel",
    "SuanPan_Status",
    "SuanPan_CheckInstallation",
)

ICON_DIR = Path(__file__).resolve().parents[1] / "resources" / "icons"

ICONS = {
    "SuanPan_CreateSolver": str(ICON_DIR / "create-solver.svg"),
    "SuanPan_AnalysisSettings": str(ICON_DIR / "analysis-settings.svg"),
    "SuanPan_Run": str(ICON_DIR / "run.svg"),
    "SuanPan_DefineConstraint": str(ICON_DIR / "define-constraint.svg"),
    "SuanPan_EditAmplitude": str(ICON_DIR / "edit-amplitude.svg"),
    "SuanPan_ExportInput": str(ICON_DIR / "export-input.svg"),
    "SuanPan_ImportResults": str(ICON_DIR / "import-results.svg"),
    "SuanPan_Cancel": str(ICON_DIR / "cancel.svg"),
    "SuanPan_Status": str(ICON_DIR / "status.svg"),
    "SuanPan_CheckInstallation": str(ICON_DIR / "check-installation.svg"),
}


def _resources(command: str, menu: str, tooltip: str) -> dict[str, str]:
    return {"Pixmap": ICONS[command], "MenuText": menu, "ToolTip": tooltip}


def _active_analysis() -> tuple[object | None, object | None]:
    document = FreeCAD.ActiveDocument
    if document is None:
        return None, None
    selection = FreeCADGui.Selection.getSelection()
    return document, analysis_of(document, selection[0] if selection else None)


def _panel(create: bool = False) -> StatusPanel | None:
    window = FreeCADGui.getMainWindow()
    panel = window.findChild(StatusPanel)
    if panel is None and create:
        panel = StatusPanel.show_panel()
    return panel


def _prompt_executable(parent: QtWidgets.QWidget, initial: str | None) -> str | None:
    directory = str(Path.home())
    if initial:
        path = Path(initial).expanduser()
        directory = str(path if path.is_dir() else path.parent)
    while True:
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            parent,
            "Select suanPan executable",
            directory,
            "All files (*)",
        )
        if not selected:
            return None
        if is_usable_executable(selected):
            return selected
        QtWidgets.QMessageBox.warning(
            parent,
            "suanPan executable",
            f"{selected} is not a VTK-enabled suanPan executable.",
        )
        directory = str(Path(selected).parent)


def _supports_amplitude(obj: object) -> bool:
    return (
        (
            getattr(obj, "TypeId", "") in ("Fem::ConstraintForce", "Fem::ConstraintDisplacement")
            or is_generic_constraint(obj)
        )
        and hasattr(obj, "EnableAmplitude")
        and hasattr(obj, "AmplitudeValues")
    )


def _amplitude_candidates() -> list[object]:
    document = FreeCAD.ActiveDocument
    if document is None:
        return []
    selection = FreeCADGui.Selection.getSelection()
    for obj in selection:
        if _supports_amplitude(obj):
            return [obj]
    analysis = analysis_of(document, selection[0] if selection else None)
    if analysis is None:
        return []
    return [obj for obj in getattr(analysis, "Group", ()) if _supports_amplitude(obj)]


class DefineConstraintCommand:
    """Create or edit a generic suanPan constraint."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources(
            "SuanPan_DefineConstraint",
            "Define generic constraint",
            "Create or edit a catalog-driven generic suanPan constraint",
        )

    def IsActive(self) -> bool:
        """Return whether a document with an analysis is open."""
        return _active_analysis()[1] is not None

    def Activated(self) -> None:
        """Open the generic constraint editor and store the accepted definition."""
        from .constraint import ConstraintDialog

        document, analysis = _active_analysis()
        if document is None or analysis is None:
            return
        selection = FreeCADGui.Selection.getSelection()
        existing = next((obj for obj in selection if is_generic_constraint(obj)), None)
        dialog = ConstraintDialog(existing, FreeCADGui.getMainWindow())
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        transaction = hasattr(document, "openTransaction")
        if transaction:
            document.openTransaction("Define suanPan constraint")
        try:
            if existing is None:
                obj = create_constraint(
                    document,
                    _constraint_name(document),
                    dialog.constraint_type,
                )
                analysis.addObject(obj)
            else:
                obj = existing
            dialog.apply(obj)
            document.recompute()
        finally:
            if transaction:
                document.commitTransaction()
        FreeCADGui.Selection.clearSelection()
        FreeCADGui.Selection.addSelection(obj)


def _constraint_name(document: object) -> str:
    base = "ConstraintSuanPan"
    if document.getObject(base) is None:
        return base
    index = 1
    while document.getObject(f"{base}{index:03d}") is not None:
        index += 1
    return f"{base}{index:03d}"


class EditAmplitudeCommand:
    """Edit the tabular amplitude attached to a force, displacement, or generic constraint."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources(
            "SuanPan_EditAmplitude",
            "Edit constraint amplitude",
            "Edit the two-column amplitude table of a load, support, or generic constraint",
        )

    def IsActive(self) -> bool:
        """Return whether an analysis with an amplitude-capable constraint is active."""
        return bool(_amplitude_candidates())

    def Activated(self) -> None:
        """Open the table editor and store the result on the selected constraint."""
        from .amplitude import AmplitudeDialog

        candidates = _amplitude_candidates()
        if not candidates:
            return
        constraint = candidates[0]
        if len(candidates) > 1:
            labels = [
                f"{getattr(obj, 'Label', getattr(obj, 'Name', 'constraint'))} "
                f"({getattr(obj, 'Name', '')})"
                for obj in candidates
            ]
            selected, accepted = QtWidgets.QInputDialog.getItem(
                FreeCADGui.getMainWindow(),
                "Edit load amplitude",
                "Constraint:",
                labels,
                0,
                False,
            )
            if not accepted:
                return
            constraint = candidates[labels.index(selected)]
        dialog = AmplitudeDialog(constraint, FreeCADGui.getMainWindow())
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        document = getattr(constraint, "Document", None)
        transaction = document is not None and hasattr(document, "openTransaction")
        if transaction:
            document.openTransaction("Edit suanPan amplitude")
        try:
            constraint.EnableAmplitude = dialog.enabled
            constraint.AmplitudeValues = list(dialog.amplitude_values)
            if document is not None:
                document.recompute()
        finally:
            if transaction:
                document.commitTransaction()


class CreateSolverCommand:
    """Create the suanPan solver object in the active analysis."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources(
            "SuanPan_CreateSolver",
            "Create suanPan solver",
            "Add a suanPan solver to the active analysis",
        )

    def IsActive(self) -> bool:
        """Return whether a document with an analysis is open."""
        return _active_analysis()[1] is not None

    def Activated(self) -> None:
        """Create or select the solver object."""
        document, analysis = _active_analysis()
        if document is None or analysis is None:
            return
        existing = solver_object(analysis)
        if existing is None:
            existing = create_solver(document)
            analysis.addObject(existing)
            document.recompute()
        FreeCADGui.Selection.clearSelection()
        FreeCADGui.Selection.addSelection(existing)


class EditAnalysisSettingsCommand:
    """Open the modal analysis settings dialog for the active analysis."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources(
            "SuanPan_AnalysisSettings",
            "Analysis settings",
            "Edit the suanPan analysis procedure, step, storage, and solver settings",
        )

    def IsActive(self) -> bool:
        """Return whether a document with an analysis is open."""
        return _active_analysis()[1] is not None

    def Activated(self) -> None:
        """Create the solver object if needed and edit its settings in a modal dialog."""
        from .settings import AnalysisSettingsDialog

        document, analysis = _active_analysis()
        if document is None or analysis is None:
            return
        solver = solver_object(analysis)
        if solver is None:
            solver = create_solver(document)
            analysis.addObject(solver)
            document.recompute()
        dialog = AnalysisSettingsDialog(solver, FreeCADGui.getMainWindow())
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        transaction = hasattr(document, "openTransaction")
        if transaction:
            document.openTransaction("Edit suanPan analysis settings")
        try:
            dialog.apply(solver)
            document.recompute()
        finally:
            if transaction:
                document.commitTransaction()
        FreeCADGui.Selection.clearSelection()
        FreeCADGui.Selection.addSelection(solver)


# Keep a descriptive alias for callers that name the command after the lone dialog.
AnalysisSettingsCommand = EditAnalysisSettingsCommand


class RunCommand:
    """Run the active analysis with suanPan without blocking the GUI."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources(
            "SuanPan_Run",
            "Run suanPan analysis",
            "Extract, solve, and publish the active analysis",
        )

    def IsActive(self) -> bool:
        """Return whether a document with an analysis is open."""
        return _active_analysis()[1] is not None

    def Activated(self) -> None:
        """Start the run and show its progress in the status panel."""
        document, analysis = _active_analysis()
        if document is None or analysis is None:
            return
        panel = _panel(create=True)
        assert panel is not None
        if panel.busy:
            panel.show()
            panel.raise_()
            QtWidgets.QMessageBox.information(
                panel, "suanPan", "A suanPan run is already in progress."
            )
            return
        executable = select_executable(
            solver_object(analysis), lambda initial: _prompt_executable(panel, initial)
        )
        if executable is None:
            panel.show()
            panel.raise_()
            return
        panel.show()
        panel.raise_()
        panel.start(document, analysis, executable=executable)


class ImportResultsCommand:
    """Import a completed run directory as a detached result without re-running."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources(
            "SuanPan_ImportResults",
            "Import suanPan results",
            "Attach the persisted results of a finished suanPan run to the active analysis",
        )

    def IsActive(self) -> bool:
        """Return whether a document with an analysis is open."""
        return _active_analysis()[1] is not None

    def Activated(self) -> None:
        """Choose a run directory and publish its results to the active analysis."""
        document, analysis = _active_analysis()
        if document is None or analysis is None:
            return
        directory = QtWidgets.QFileDialog.getExistingDirectory(
            FreeCADGui.getMainWindow(),
            "Select a suanPan run directory",
            str(default_root()),
        )
        if not directory:
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        try:
            outcome = import_run_directory(document, analysis, directory)
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        panel = _panel(create=True)
        assert panel is not None
        if outcome.succeeded:
            published = outcome.published
            name = getattr(published, "Label", None) or getattr(published, "Name", "results")
            panel.report(outcome.diagnostics, summary=f"imported detached results as {name!r}")
            panel.show()
            panel.raise_()
            return
        panel.report(outcome.diagnostics, summary="detached import failed")
        panel.show()
        panel.raise_()
        errors = [item.render() for item in outcome.diagnostics if item.severity is Severity.ERROR]
        QtWidgets.QMessageBox.critical(
            FreeCADGui.getMainWindow(),
            "suanPan import",
            "\n".join(errors) or "the run directory could not be imported",
        )


class ExportInputCommand:
    """Compile the active analysis and export its suanPan input deck."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources(
            "SuanPan_ExportInput",
            "Export suanPan model input",
            "Compile the active analysis and export the suanPan input deck to a chosen file",
        )

    def IsActive(self) -> bool:
        """Return whether a document with an analysis is open."""
        return _active_analysis()[1] is not None

    def Activated(self) -> None:
        """Choose a destination and write the deterministic input deck."""
        document, analysis = _active_analysis()
        if document is None or analysis is None:
            return
        initial = _export_start_path(document)
        selected, _ = QtWidgets.QFileDialog.getSaveFileName(
            FreeCADGui.getMainWindow(),
            "Export suanPan model input",
            str(initial),
            "suanPan model input (*.supan);;All files (*)",
        )
        if not selected:
            return
        destination = Path(selected)
        if not destination.exists() and not destination.suffix:
            destination = destination.with_name(f"{destination.name}.supan")
        panel = _panel(create=True)
        assert panel is not None
        try:
            outcome = export_model_input(document, analysis, destination, as_directory=False)
        except DiagnosticError as error:
            _show_export_diagnostics(panel, error.diagnostics, "model input export failed")
            return
        except Exception as error:
            panel.report((), summary=f"model input export failed: {error}")
            panel.show()
            panel.raise_()
            QtWidgets.QMessageBox.critical(
                FreeCADGui.getMainWindow(),
                "suanPan export",
                f"Could not export the suanPan model input:\n{error}",
            )
            return
        panel.report(
            outcome.diagnostics,
            summary=f"exported suanPan model input to {outcome.input_path}",
        )
        panel.show()
        panel.raise_()


def _export_start_path(document: object) -> Path:
    filename = str(getattr(document, "FileName", "") or "")
    directory = Path(filename).parent if filename else Path.home()
    return directory / "model.supan"


def _show_export_diagnostics(
    panel: StatusPanel,
    diagnostics: tuple[Diagnostic, ...],
    summary: str,
) -> None:
    panel.report(diagnostics, summary=summary)
    panel.show()
    panel.raise_()
    errors = [item.render() for item in diagnostics if item.severity is Severity.ERROR]
    QtWidgets.QMessageBox.critical(
        FreeCADGui.getMainWindow(),
        "suanPan export",
        "\n".join(errors) or "the suanPan model input could not be exported",
    )


class CancelCommand:
    """Cancel the running suanPan process."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources(
            "SuanPan_Cancel",
            "Cancel suanPan run",
            "Terminate the running suanPan process",
        )

    def IsActive(self) -> bool:
        """Return whether a run is currently executing."""
        panel = _panel()
        return panel is not None and panel.busy

    def Activated(self) -> None:
        """Cancel the active run."""
        panel = _panel()
        if panel is not None:
            panel.cancel()


class StatusCommand:
    """Show or hide the suanPan status panel."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources(
            "SuanPan_Status",
            "suanPan status",
            "Show the suanPan run status and output panel",
        )

    def IsActive(self) -> bool:
        """Return whether the command is available."""
        return True

    def Activated(self) -> None:
        """Toggle the status panel visibility."""
        panel = _panel(create=True)
        assert panel is not None
        panel.setVisible(not panel.isVisible())


class CheckInstallationCommand:
    """Run the VTK export smoke test against the configured executable."""

    def GetResources(self) -> dict[str, str]:
        """Return command presentation metadata."""
        return _resources(
            "SuanPan_CheckInstallation",
            "Check suanPan installation",
            "Verify that the configured suanPan build writes a readable VTK dataset",
        )

    def IsActive(self) -> bool:
        """Return whether the command is available."""
        return True

    def Activated(self) -> None:
        """Run the smoke test and report the result."""
        _document, analysis = _active_analysis()
        executable = discover_executable(solver_object(analysis) if analysis is not None else None)
        if executable is None:
            QtWidgets.QMessageBox.warning(
                FreeCADGui.getMainWindow(),
                "suanPan",
                "No suanPan executable was found. Set it in the preference page or the "
                "SUANPAN_EXECUTABLE environment variable.",
            )
            return
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
        failed = False
        try:
            diagnostics = check_installation(executable)
            message = "\n".join(item.render() for item in diagnostics)
            failed = any(item.severity is Severity.ERROR for item in diagnostics)
        except Exception as error:
            message = str(error)
            failed = True
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        if failed:
            QtWidgets.QMessageBox.critical(
                FreeCADGui.getMainWindow(), "suanPan installation", message
            )
        else:
            QtWidgets.QMessageBox.information(
                FreeCADGui.getMainWindow(),
                "suanPan installation",
                f"{executable} produced a readable VTK multiblock dataset.",
            )


def register() -> None:
    """Register every suanPan command with the GUI once."""
    existing = set(FreeCADGui.listCommands())
    commands = {
        "SuanPan_CreateSolver": CreateSolverCommand(),
        "SuanPan_AnalysisSettings": EditAnalysisSettingsCommand(),
        "SuanPan_Run": RunCommand(),
        "SuanPan_DefineConstraint": DefineConstraintCommand(),
        "SuanPan_EditAmplitude": EditAmplitudeCommand(),
        "SuanPan_ExportInput": ExportInputCommand(),
        "SuanPan_ImportResults": ImportResultsCommand(),
        "SuanPan_Cancel": CancelCommand(),
        "SuanPan_Status": StatusCommand(),
        "SuanPan_CheckInstallation": CheckInstallationCommand(),
    }
    for name in COMMANDS:
        if name not in existing:
            FreeCADGui.addCommand(name, commands[name])
