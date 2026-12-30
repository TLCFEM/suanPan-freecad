"""Catalog-driven editor for generic suanPan constraints."""

from __future__ import annotations

import math
from collections.abc import Mapping

from PySide6 import QtWidgets

from ..adapters.freecad.constraints import resolve_constraint_key
from ..catalog.conditions import dof_name
from ..catalog.registry import CATALOG
from ..framework.fields import REQUIRED, FieldDefinition, ValueType
from ..framework.model import ConstraintTerm

__all__ = ["ConstraintDialog"]


def _split_row(raw: str) -> tuple[str, str, str] | None:
    text = str(raw).strip()
    if not text:
        return None
    parts = [part.strip() for part in text.split(",")] if "," in text else text.split()
    if len(parts) != 3 or any(not part for part in parts):
        return None
    return parts[0], parts[1], parts[2]


def _format_value(value: object) -> str:
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


class _TermEditor(QtWidgets.QWidget):
    """Three-column node, DOF, and weight table for a constraint term field."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QtWidgets.QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(["Node", "DOF", "Weight"])
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.AllEditTriggers)
        layout.addWidget(self.table)

        buttons = QtWidgets.QHBoxLayout()
        add_button = QtWidgets.QPushButton("Add term")
        add_button.clicked.connect(self._add_term)
        buttons.addWidget(add_button)
        remove_button = QtWidgets.QPushButton("Remove selected")
        remove_button.clicked.connect(self._remove_terms)
        buttons.addWidget(remove_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

    def set_rows(self, rows: object) -> None:
        """Populate the table from formatted term rows."""
        self.table.setRowCount(0)
        for raw in rows or ():
            parsed = _split_row(str(raw))
            if parsed is not None:
                self._append_row(*parsed)

    def _append_row(self, node: str, dof: str, weight: str) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        for column, text in enumerate((node, dof, weight)):
            self.table.setItem(row, column, QtWidgets.QTableWidgetItem(text))

    def _add_term(self) -> None:
        self._append_row("", "UX", "1")
        row = self.table.rowCount() - 1
        self.table.setCurrentCell(row, 0)
        self.table.editItem(self.table.item(row, 0))

    def _remove_terms(self) -> None:
        rows = sorted(
            {index.row() for index in self.table.selectionModel().selectedRows()},
            reverse=True,
        )
        if not rows and self.table.rowCount():
            rows = [self.table.rowCount() - 1]
        for row in rows:
            self.table.removeRow(row)

    def rows(self) -> tuple[str, ...]:
        """Return the formatted table rows, skipping completely blank rows."""
        result: list[str] = []
        for row in range(self.table.rowCount()):
            cells = []
            for column in range(3):
                item = self.table.item(row, column)
                cells.append("" if item is None else item.text().strip())
            if not any(cells):
                continue
            result.append(", ".join(cells))
        return tuple(result)

    def terms(self) -> tuple[ConstraintTerm, ...]:
        """Parse and validate the table rows into framework terms."""
        terms: list[ConstraintTerm] = []
        seen: set[tuple[str, str]] = set()
        for index, row in enumerate(self.rows(), start=1):
            parsed = _split_row(row)
            if parsed is None:
                raise ValueError(
                    f"term {index} must have three comma-separated node, DOF, and weight values"
                )
            node_text, dof_text, weight_text = parsed
            try:
                node = str(int(node_text))
            except ValueError:
                node = node_text
            try:
                dof = dof_name(dof_text)
            except KeyError as error:
                raise ValueError(
                    f"term {index} uses unsupported degree of freedom {dof_text!r}"
                ) from error
            try:
                weight = float(weight_text)
            except ValueError as error:
                raise ValueError(
                    f"term {index} has a non-numeric weight {weight_text!r}"
                ) from error
            if not math.isfinite(weight):
                raise ValueError(f"term {index} weight must be finite")
            if weight == 0.0:
                raise ValueError(f"term {index} weight must be non-zero")
            identity = (node, dof)
            if identity in seen:
                raise ValueError(f"term {index} repeats node {node!r} degree of freedom {dof!r}")
            seen.add(identity)
            terms.append(ConstraintTerm(node, dof, weight))
        if not terms:
            raise ValueError("add at least one node, DOF, and weight term")
        return tuple(terms)


class _ChoiceEditor(QtWidgets.QComboBox):
    def __init__(
        self,
        choices: tuple[object, ...],
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        for choice in choices:
            self.addItem(str(choice), choice)

    def set_value(self, value: object) -> None:
        index = self.findText(str(value))
        if index >= 0:
            self.setCurrentIndex(index)

    def value(self) -> object:
        return self.currentData()


class _TextEditor(QtWidgets.QLineEdit):
    def __init__(self, declaration: FieldDefinition) -> None:
        super().__init__()
        default = declaration.default
        if default is not REQUIRED and default is not None:
            self.setText(_format_value(default))


class ConstraintDialog(QtWidgets.QDialog):
    """Create or edit a generic constraint driven by the capability catalog."""

    def __init__(
        self,
        constraint: object | None = None,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._constraint = constraint
        self._keys = tuple(CATALOG.constraints)
        self._editors: dict[str, dict[str, QtWidgets.QWidget]] = {}
        self._selected_key = self._keys[0]
        self._values: dict[str, object] = {}
        self._term_values: dict[str, tuple[str, ...]] = {}
        self.setWindowTitle("Generic constraint")
        self.setModal(True)
        self.resize(560, 440)
        self._build_ui()
        self._populate_existing(constraint)

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        form = QtWidgets.QFormLayout()
        self.type_combo = QtWidgets.QComboBox()
        for key in self._keys:
            definition = CATALOG.constraint(key)
            self.type_combo.addItem(f"{key} ({definition.solver_token})", key)
        self.type_combo.currentIndexChanged.connect(self._type_changed)
        form.addRow("Constraint type", self.type_combo)
        layout.addLayout(form)

        self.description = QtWidgets.QLabel()
        self.description.setWordWrap(True)
        layout.addWidget(self.description)

        self.parameter_stack = QtWidgets.QStackedWidget()
        for key in self._keys:
            definition = CATALOG.constraint(key)
            page = QtWidgets.QWidget()
            page_form = QtWidgets.QFormLayout(page)
            editors: dict[str, QtWidgets.QWidget] = {}
            for declaration in definition.parameters:
                editor = self._make_editor(definition, declaration)
                editors[declaration.key] = editor
                label = declaration.key
                if declaration.required:
                    label += " *"
                tooltip = declaration.doc or definition.description
                if tooltip:
                    editor.setToolTip(tooltip)
                page_form.addRow(label, editor)
            if not definition.parameters:
                page_form.addRow(QtWidgets.QLabel("This constraint has no parameters."))
            self._editors[key] = editors
            self.parameter_stack.addWidget(page)
        layout.addWidget(self.parameter_stack, 1)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._type_changed(0)

    def _make_editor(
        self,
        definition: object,
        declaration: FieldDefinition,
    ) -> QtWidgets.QWidget:
        term_fields = getattr(definition, "term_fields", ())
        if declaration.key in term_fields or declaration.value_type is ValueType.MATRIX:
            return _TermEditor()
        if declaration.value_type is ValueType.FLAG:
            return QtWidgets.QCheckBox()
        if declaration.value_type is ValueType.CHOICE or declaration.choices:
            return _ChoiceEditor(tuple(declaration.choices))
        return _TextEditor(declaration)

    def _type_changed(self, index: int) -> None:
        if index < 0:
            return
        key = self.type_combo.itemData(index)
        self._selected_key = str(key)
        self.parameter_stack.setCurrentIndex(index)
        definition = CATALOG.constraint(self._selected_key)
        self.description.setText(definition.description or definition.solver_token)

    def _populate_existing(self, constraint: object | None) -> None:
        if constraint is None:
            return
        key = resolve_constraint_key(getattr(constraint, "ConstraintType", ""))
        if key is not None and key in self._keys:
            self.type_combo.setCurrentIndex(self._keys.index(key))
        definition = CATALOG.constraint(self._selected_key)
        raw = _parameter_map(constraint)
        known = {name.lower(): name for name in definition.parameter_names}
        values: dict[str, object] = {}
        for raw_name, raw_value in raw.items():
            name = known.get(str(raw_name).strip().lower())
            if name is None:
                continue
            values[name] = raw_value
        rows = _entry_rows(constraint)
        for declaration in definition.parameters:
            name = declaration.key
            editor = self._editors[definition.key][name]
            if name in definition.term_fields:
                if name in values and isinstance(editor, _TermEditor):
                    editor.set_rows(_parse_rows(values[name]))
                elif rows and isinstance(editor, _TermEditor):
                    editor.set_rows(rows)
                continue
            if name not in values and name == "magnitude" and hasattr(constraint, "Magnitude"):
                values[name] = constraint.Magnitude
            if name in values:
                _set_editor_value(editor, values[name])

    def _accept(self) -> None:
        definition = CATALOG.constraint(self._selected_key)
        editors = self._editors[self._selected_key]
        values: dict[str, object] = {}
        terms: dict[str, tuple[str, ...]] = {}
        try:
            for declaration in definition.parameters:
                editor = editors[declaration.key]
                if declaration.key in definition.term_fields:
                    if not isinstance(editor, _TermEditor):
                        raise ValueError(f"field {declaration.key!r} is not a term table")
                    editor.terms()
                    terms[declaration.key] = editor.rows()
                    continue
                value = _read_editor_value(editor, declaration)
                problems = declaration.validate(value)
                if problems:
                    raise ValueError("; ".join(problems))
                values[declaration.key] = value
            for validator in definition.validators:
                problems = validator(values)
                if problems:
                    raise ValueError("; ".join(problems))
        except ValueError as error:
            QtWidgets.QMessageBox.warning(
                self,
                "Generic constraint",
                f"The constraint definition is invalid:\n{error}",
            )
            return
        self._values = values
        self._term_values = terms
        self.accept()

    @property
    def constraint_type(self) -> str:
        """Return the selected catalog constraint key."""
        return self._selected_key

    @property
    def parameter_values(self) -> dict[str, object]:
        """Return validated scalar parameter values."""
        return dict(self._values)

    @property
    def term_rows(self) -> dict[str, tuple[str, ...]]:
        """Return term rows by declared term field name."""
        return dict(self._term_values)

    def apply(self, obj: object) -> None:
        """Store the edited definition on a generic FreeCAD constraint object."""
        definition = CATALOG.constraint(self._selected_key)
        obj.ConstraintType = self._selected_key
        parameters: dict[str, str] = {
            str(key): _format_value(value) for key, value in self._values.items()
        }
        term_fields = list(definition.term_fields)
        for index, name in enumerate(term_fields):
            rows = list(self._term_values.get(name, ()))
            if index == 0:
                obj.Entries = rows
            else:
                parameters[name] = "\n".join(rows)
        if not term_fields:
            obj.Entries = []
        if "Magnitude" in getattr(obj, "PropertiesList", ()):
            magnitude = self._values.get("magnitude")
            obj.Magnitude = float(magnitude) if isinstance(magnitude, int | float) else 0.0
        obj.Parameters = parameters
        obj.ConstraintParameters = {}
        if "Terms" in getattr(obj, "PropertiesList", ()):
            obj.Terms = []


def _set_editor_value(editor: QtWidgets.QWidget, value: object) -> None:
    if isinstance(editor, _TermEditor):
        editor.set_rows(_parse_rows(value))
    elif isinstance(editor, _ChoiceEditor):
        editor.set_value(value)
    elif isinstance(editor, QtWidgets.QCheckBox):
        token = str(value).strip().lower()
        editor.setChecked(token in {"true", "1", "yes", "on"})
    elif isinstance(editor, QtWidgets.QLineEdit):
        editor.setText(_format_value(value))


def _read_editor_value(editor: QtWidgets.QWidget, declaration: FieldDefinition) -> object:
    if isinstance(editor, _ChoiceEditor):
        return editor.value()
    if isinstance(editor, QtWidgets.QCheckBox):
        return editor.isChecked()
    if isinstance(editor, QtWidgets.QLineEdit):
        text = editor.text().strip()
        if declaration.value_type is ValueType.INTEGER:
            try:
                return int(text)
            except ValueError as error:
                raise ValueError(f"field {declaration.key!r} must be an integer") from error
        if declaration.value_type in (ValueType.REAL, ValueType.QUANTITY):
            try:
                number = float(text)
            except ValueError as error:
                raise ValueError(
                    f"field {declaration.key!r} must be a finite real number"
                ) from error
            if not math.isfinite(number):
                raise ValueError(f"field {declaration.key!r} must be a finite real number")
            return number
        return text
    raise ValueError(f"field {declaration.key!r} has no supported editor")


def _parse_rows(raw: object) -> list[str]:
    if isinstance(raw, str):
        return [part.strip() for part in raw.replace(";", "\n").splitlines() if part.strip()]
    if isinstance(raw, tuple | list):
        return [str(item) for item in raw]
    return [str(raw)]


def _parameter_map(obj: object) -> dict[str, object]:
    combined: dict[str, object] = {}
    for name in ("Parameters", "ConstraintParameters"):
        raw = getattr(obj, name, None)
        if not isinstance(raw, Mapping):
            continue
        for key, value in raw.items():
            text = str(key).strip()
            if text and text not in combined:
                combined[text] = value
    return combined


def _entry_rows(obj: object) -> list[str]:
    for name in ("Entries", "Terms"):
        raw = getattr(obj, name, None)
        if raw is None:
            continue
        rows = _parse_rows(raw)
        if rows and any(item.strip() for item in rows):
            return rows
    return []
