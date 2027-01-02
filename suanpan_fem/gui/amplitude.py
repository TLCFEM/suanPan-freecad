"""Table editor for FreeCAD force and displacement constraint amplitudes."""

from __future__ import annotations

from pathlib import Path

from PySide6 import QtWidgets

from ..framework.amplitude import (
    format_amplitude_values,
    parse_amplitude_rows,
    parse_amplitude_text,
)
from ..framework.units import format_number
from .editors import RowTable

__all__ = ["AmplitudeDialog"]

_DEFAULT_ROWS = (("0", "0"), ("1", "1"))


class AmplitudeDialog(QtWidgets.QDialog):
    """Edit an ``EnableAmplitude`` flag and its two-column ``AmplitudeValues`` table."""

    def __init__(self, constraint: object, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._constraint = constraint
        self._enabled = bool(getattr(constraint, "EnableAmplitude", False))
        self._values: tuple[str, ...] = ()
        self._directory = Path.home()
        self.setWindowTitle(f"Amplitude - {getattr(constraint, 'Label', 'constraint')}")
        self.setModal(True)
        self.resize(460, 360)
        self._build_ui()
        self._populate(getattr(constraint, "AmplitudeValues", ()) or ())

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        self.enable = QtWidgets.QCheckBox("Enable tabular amplitude")
        self.enable.setChecked(self._enabled)
        layout.addWidget(self.enable)

        hint = QtWidgets.QLabel(
            "Enter time and magnitude multiplier rows. Times must be finite, numeric, and "
            "strictly increasing."
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.table = RowTable("Time (s)", "Magnitude")
        layout.addWidget(self.table)
        row_buttons = self.table.controls("Add row", self._add_row)
        load_button = QtWidgets.QPushButton("Load from file...")
        load_button.clicked.connect(self._load_from_file)
        row_buttons.addWidget(load_button)
        row_buttons.addStretch(1)
        layout.addLayout(row_buttons)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    @property
    def enabled(self) -> bool:
        """Return the edited amplitude enable flag."""
        return self._enabled

    @property
    def amplitude_values(self) -> tuple[str, ...]:
        """Return the edited rows formatted for the FreeCAD string-list property."""
        return self._values

    def _populate(self, rows: object) -> None:
        items = tuple(str(row) for row in rows)
        if not items:
            items = tuple(f"{time}, {value}" for time, value in _DEFAULT_ROWS)
        self.table.setRowCount(0)
        for raw in items:
            time_text, value_text = _split_row(raw)
            self.table.append_row(time_text, value_text)

    def _add_row(self) -> None:
        time_text = "0"
        if self.table.rowCount():
            previous = self.table.cell_text(self.table.rowCount() - 1, 0)
            try:
                time_text = format_number(float(previous) + 1.0)
            except ValueError:
                time_text = "0"
        self.table.append_row(time_text, "0", edit=True)

    def _load_from_file(self) -> None:
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Load amplitude from text file",
            str(self._directory),
            "Text files (*.txt *.dat *.csv);;All files (*)",
        )
        if not selected:
            return
        path = Path(selected)
        self._directory = path.parent
        try:
            text = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError) as error:
            QtWidgets.QMessageBox.critical(
                self,
                "Amplitude file",
                f"Could not read {path}:\n{error}",
            )
            return
        points, issues = parse_amplitude_text(text)
        if issues:
            QtWidgets.QMessageBox.warning(
                self,
                "Amplitude file",
                "The amplitude file is invalid:\n" + "\n".join(issues),
            )
            return
        self._populate(format_amplitude_values(points))
        self.enable.setChecked(True)

    def _accept(self) -> None:
        rows: list[str] = []
        for row in range(self.table.rowCount()):
            time_text = self.table.cell_text(row, 0)
            value_text = self.table.cell_text(row, 1)
            if not time_text and not value_text:
                continue
            rows.append(f"{time_text}, {value_text}")
        enabled = self.enable.isChecked()
        if rows or enabled:
            points, issues = parse_amplitude_rows(rows)
            if issues:
                QtWidgets.QMessageBox.warning(
                    self,
                    "Amplitude table",
                    "The amplitude table is invalid:\n" + "\n".join(issues),
                )
                return
        else:
            points = ()
        self._enabled = enabled
        self._values = format_amplitude_values(points)
        self.accept()


def _split_row(raw: str) -> tuple[str, str]:
    text = raw.strip()
    if "," in text:
        first, second = text.split(",", 1)
        return first.strip(), second.strip()
    parts = text.split(None, 1)
    if len(parts) == 2:
        return parts[0], parts[1]
    if len(parts) == 1:
        return parts[0], ""
    return "", ""
