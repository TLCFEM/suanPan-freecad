"""FreeCAD preference page for the suanPan backend."""

from __future__ import annotations

from pathlib import Path

from PySide6 import QtWidgets

from ..adapters.freecad.preferences import executable_preference, set_executable_preference

__all__ = ["DlgSettingsSuanPan"]


class DlgSettingsSuanPan(QtWidgets.QWidget):
    """Configure the suanPan executable used when a solver object has none."""

    def __init__(self) -> None:
        super().__init__()
        layout = QtWidgets.QFormLayout(self)

        self._executable = QtWidgets.QLineEdit(self)
        self._executable.setPlaceholderText("suanPan executable, empty searches the environment")
        browse = QtWidgets.QPushButton("Browse...", self)
        browse.clicked.connect(self._browse)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self._executable, 1)
        row.addWidget(browse)
        layout.addRow("suanPan executable", row)

        hint = QtWidgets.QLabel(
            "The solver object's Executable property takes precedence, then this setting, "
            "then the SUANPAN_EXECUTABLE environment variable, then suanPan, suanpan, sp, "
            "suanPan.exe, suanpan.exe, or sp.exe on PATH.",
            self,
        )
        hint.setWordWrap(True)
        layout.addRow(hint)
        self.loadSettings()

    def _browse(self) -> None:
        start = self._executable.text() or str(Path.home())
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Select suanPan executable", start)
        if path:
            self._executable.setText(path)

    def loadSettings(self) -> None:
        """Load the stored executable path into the form."""
        self._executable.setText(executable_preference() or "")

    def saveSettings(self) -> None:
        """Persist the executable path from the form."""
        set_executable_preference(self._executable.text())
