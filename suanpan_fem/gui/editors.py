"""Shared Qt editors for catalog choices and tabular solver inputs."""

from __future__ import annotations

from collections.abc import Callable

from PySide6 import QtWidgets


class RowTable(QtWidgets.QTableWidget):
    """Edit text rows with uniform selection and insertion behavior."""

    def __init__(self, *headers: str) -> None:
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.AllEditTriggers)

    def controls(self, label: str, add: Callable[[], None]) -> QtWidgets.QHBoxLayout:
        """Build the add and remove buttons for this table."""
        buttons = QtWidgets.QHBoxLayout()
        for text, action in ((label, add), ("Remove selected", self.remove_selected)):
            button = QtWidgets.QPushButton(text)
            button.clicked.connect(action)
            buttons.addWidget(button)
        return buttons

    def append_row(self, *values: str, edit: bool = False) -> None:
        """Insert a row and optionally start editing its first cell."""
        row = self.rowCount()
        self.insertRow(row)
        for column, text in enumerate(values):
            self.setItem(row, column, QtWidgets.QTableWidgetItem(text))
        if edit:
            self.setCurrentCell(row, 0)
            self.editItem(self.item(row, 0))

    def remove_selected(self) -> None:
        """Remove selected rows, falling back to the last row."""
        rows = [index.row() for index in self.selectionModel().selectedRows()]
        if not rows and self.rowCount():
            rows.append(self.rowCount() - 1)
        for row in sorted(rows, reverse=True):
            self.removeRow(row)

    def cell_text(self, row: int, column: int) -> str:
        """Return stripped cell text, including an empty string for a missing item."""
        item = self.item(row, column)
        return "" if item is None else item.text().strip()


class ChoiceEditor(QtWidgets.QComboBox):
    """Combo box storing the declared values of a catalog field."""

    def __init__(self, choices: tuple[object, ...]) -> None:
        super().__init__()
        for choice in choices:
            self.addItem(str(choice), choice)

    def set_value(self, value: object) -> None:
        """Select *value* by data or text."""
        index = self.findData(value)
        if index < 0:
            index = self.findText(str(value))
        if index >= 0:
            self.setCurrentIndex(index)

    def value(self) -> object:
        """Return the selected choice."""
        return self.currentData()
