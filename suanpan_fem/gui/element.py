"""Catalog-driven element option editor."""

from __future__ import annotations

import math
from collections.abc import Mapping

from PySide6 import QtCore, QtWidgets

from ..catalog.formulations import FORMULATIONS, FormulationDefinition
from ..framework.fields import REQUIRED, FieldDefinition, ValueType
from ..framework.units import Quantity, format_number

__all__ = ["ElementOptionsWidget"]

_OPTION_LABELS = {
    "int_pt": "Integration points",
    "int_scheme": "Integration scheme",
    "log_strain": "Logarithmic strain",
    "num_ip": "Integration points",
    "objective_length": "Objective length",
    "penalty": "Hourglass penalty multiplier",
    "reduced_scheme": "Reduced integration",
    "rigidity": "Rigidity",
    "simplified": "Simplified formulation",
    "update_area": "Update cross-section area",
}


def _option_label(declaration: FieldDefinition) -> str:
    """Return a readable form label for an element option field."""
    return _OPTION_LABELS.get(declaration.key, declaration.key.replace("_", " ").capitalize())


def _format_option_value(value: object) -> str:
    """Format a parsed option value for editing and storage."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Quantity):
        return format_number(value.value)
    if isinstance(value, int | float):
        return format_number(value)
    return str(value)


def _parse_option_text(declaration: FieldDefinition, text: str) -> object:
    """Parse a text value according to an element field declaration."""
    raw = text.strip()
    kind = declaration.value_type
    if kind is ValueType.FLAG:
        lowered = raw.lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
        raise ValueError(f"{declaration.key!r} must be true or false")
    if kind is ValueType.INTEGER:
        try:
            return int(raw)
        except ValueError as error:
            raise ValueError(f"{declaration.key!r} must be an integer") from error
    if kind is ValueType.REAL:
        try:
            number = float(raw)
        except ValueError as error:
            raise ValueError(f"{declaration.key!r} must be a finite number") from error
        if not math.isfinite(number):
            raise ValueError(f"{declaration.key!r} must be a finite number")
        return number
    if kind is ValueType.QUANTITY:
        try:
            number = float(raw)
        except ValueError as error:
            raise ValueError(f"{declaration.key!r} must be a finite quantity") from error
        if not math.isfinite(number):
            raise ValueError(f"{declaration.key!r} must be a finite quantity")
        return Quantity(number, declaration.dimension)
    if kind in (ValueType.CHOICE, ValueType.KEYWORD, ValueType.TEXT):
        return raw
    raise ValueError(f"{declaration.key!r} uses unsupported value type {kind.value!r}")


def _option_tooltip(declaration: FieldDefinition) -> str:
    """Return a tooltip describing an element option field."""
    parts = [declaration.doc or f"Catalog element option {declaration.key!r}."]
    if declaration.default is not REQUIRED and declaration.default is not None:
        parts.append(f"Default: {_format_option_value(declaration.default)}.")
    if declaration.choices:
        parts.append("Choices: " + ", ".join(str(choice) for choice in declaration.choices) + ".")
    parts.append("Optional; reset to the default to omit the override.")
    return " ".join(parts)


class _ChoiceEditor(QtWidgets.QComboBox):
    """Combo box storing an element option's declared choices."""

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


class ElementOptionsWidget(QtWidgets.QWidget):
    """Select an element formulation and edit its catalog-declared options."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._preserved: dict[str, str] = {}
        self._editors: dict[str, dict[str, QtWidgets.QWidget]] = {}
        self._pages: dict[str, QtWidgets.QWidget] = {}
        self._formulations: tuple[FormulationDefinition, ...] = tuple(
            definition for definition in FORMULATIONS.values() if definition.option_fields
        )

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(form)

        self.formulation_combo = QtWidgets.QComboBox()
        self.formulation_combo.setToolTip(
            "Element formulation whose optional suanPan command fields are edited"
        )
        for definition in self._formulations:
            label = f"{definition.solver_token} ({definition.key})"
            self.formulation_combo.addItem(label, definition.key)
            index = self.formulation_combo.count() - 1
            self.formulation_combo.setItemData(
                index,
                definition.description,
                QtCore.Qt.ItemDataRole.ToolTipRole,
            )
        self.formulation_combo.currentIndexChanged.connect(self._formulation_changed)
        form.addRow("Formulation options", self.formulation_combo)

        self.option_description = QtWidgets.QLabel()
        self.option_description.setWordWrap(True)
        form.addRow(self.option_description)

        self.option_stack = QtWidgets.QStackedWidget()
        self.parameter_stack = self.option_stack
        form.addRow(self.option_stack)

        self.option_hint = QtWidgets.QLabel(
            "Optional element options are stored on the solver as "
            "'<formulation>.<option>' entries and omitted from the deck when left at their "
            "catalog defaults."
        )
        self.option_hint.setWordWrap(True)
        form.addRow(self.option_hint)
        layout.addStretch(1)

        self._build_pages()
        self._formulation_changed(self.formulation_combo.currentIndex())

    @property
    def option_editors(self) -> dict[str, dict[str, QtWidgets.QWidget]]:
        """Return option editors keyed by formulation key and field name."""
        return self._editors

    def _build_pages(self) -> None:
        """Create one option page per formulation that declares element options."""
        for definition in self._formulations:
            page = QtWidgets.QWidget()
            page_form = QtWidgets.QFormLayout(page)
            page_form.setFieldGrowthPolicy(
                QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
            )
            editors: dict[str, QtWidgets.QWidget] = {}
            for declaration in definition.option_fields:
                editor = self._make_editor(declaration)
                editor.setToolTip(_option_tooltip(declaration))
                editors[declaration.key] = editor
                page_form.addRow(_option_label(declaration), editor)
            self._editors[definition.key] = editors
            self._pages[definition.key] = page
            self.option_stack.addWidget(page)
            self._reset_page(definition.key)
        if not self._formulations:
            self.formulation_combo.addItem("No element options declared", None)
            self.formulation_combo.setEnabled(False)

    def _make_editor(self, declaration: FieldDefinition) -> QtWidgets.QWidget:
        """Create the editor matching one option declaration."""
        if declaration.value_type is ValueType.FLAG:
            return QtWidgets.QCheckBox()
        if declaration.value_type is ValueType.CHOICE or declaration.choices:
            return _ChoiceEditor(tuple(declaration.choices))
        return QtWidgets.QLineEdit()

    def _reset_page(self, formulation_key: str) -> None:
        """Populate a formulation page with catalog defaults."""
        definition = FORMULATIONS[formulation_key]
        for declaration in definition.option_fields:
            editor = self._editors[formulation_key][declaration.key]
            value = declaration.default if declaration.default is not REQUIRED else None
            self._set_editor_value(editor, declaration, value)

    def _set_editor_value(
        self,
        editor: QtWidgets.QWidget,
        declaration: FieldDefinition,
        value: object,
    ) -> None:
        """Set one editor from a parsed option value."""
        if isinstance(editor, _ChoiceEditor):
            if value is not None:
                editor.set_value(value)
        elif isinstance(editor, QtWidgets.QCheckBox):
            if isinstance(value, str):
                editor.setChecked(value.strip().lower() in {"1", "true", "yes", "on"})
            else:
                editor.setChecked(bool(value) if value is not None else False)
        elif isinstance(editor, QtWidgets.QLineEdit):
            editor.setText("" if value is None else _format_option_value(value))

    def _editor_value(
        self,
        editor: QtWidgets.QWidget,
        declaration: FieldDefinition,
    ) -> object:
        """Read and validate one editor value, treating blank input as the default."""
        if isinstance(editor, _ChoiceEditor):
            value = editor.value()
        elif isinstance(editor, QtWidgets.QCheckBox):
            value = editor.isChecked()
        elif isinstance(editor, QtWidgets.QLineEdit):
            text = editor.text().strip()
            if not text:
                if declaration.default is REQUIRED:
                    raise ValueError(f"{_option_label(declaration)} is required")
                return declaration.default
            value = _parse_option_text(declaration, text)
        else:
            raise ValueError(f"{_option_label(declaration)} has an unsupported editor")
        problems = declaration.validate(value)
        if problems:
            raise ValueError(f"{_option_label(declaration)}: {'; '.join(problems)}")
        return value

    def set_parameters(self, parameters: object) -> None:
        """Load solver element parameters into their catalog pages."""
        self._preserved.clear()
        for definition in self._formulations:
            self._reset_page(definition.key)
        if not isinstance(parameters, Mapping):
            return
        for raw_key, raw_value in parameters.items():
            key = str(raw_key).strip()
            if "." not in key:
                self._preserved[key] = str(raw_value)
                continue
            formulation_key, name = key.rsplit(".", 1)
            definition = FORMULATIONS.get(formulation_key)
            declaration = (
                next(
                    (item for item in definition.option_fields if item.key == name),
                    None,
                )
                if definition is not None
                else None
            )
            if declaration is None:
                self._preserved[key] = str(raw_value)
                continue
            editor = self._editors.get(formulation_key, {}).get(name)
            if editor is None:
                self._preserved[key] = str(raw_value)
                continue
            try:
                if isinstance(editor, _ChoiceEditor):
                    value = str(raw_value).strip()
                    if value not in declaration.choices:
                        raise ValueError
                elif isinstance(editor, QtWidgets.QCheckBox):
                    value = _parse_option_text(declaration, str(raw_value))
                else:
                    value = _parse_option_text(declaration, str(raw_value))
                self._set_editor_value(editor, declaration, value)
            except ValueError:
                self._preserved[key] = str(raw_value)

    def selected_formulation(self) -> str | None:
        """Return the selected formulation key, if any."""
        index = self.formulation_combo.currentIndex()
        if index < 0:
            return None
        value = self.formulation_combo.itemData(index)
        return None if value is None else str(value)

    def select_formulation(self, key: str) -> None:
        """Select *key* when it declares element options."""
        index = self.formulation_combo.findData(key)
        if index >= 0:
            self.formulation_combo.setCurrentIndex(index)

    def accept_values(self) -> dict[str, str]:
        """Validate all pages and return non-default option overrides as strings."""
        values = dict(self._preserved)
        for definition in self._formulations:
            editors = self._editors[definition.key]
            for declaration in definition.option_fields:
                value = self._editor_value(editors[declaration.key], declaration)
                if value == declaration.default:
                    continue
                values[f"{definition.key}.{declaration.key}"] = _format_option_value(value)
        return values

    def _formulation_changed(self, index: int) -> None:
        """Show the selected formulation's page and description."""
        if index < 0:
            self.option_stack.setCurrentIndex(0)
            self.option_description.setText("No element options are declared.")
            return
        key = self.formulation_combo.itemData(index)
        if key is None:
            self.option_stack.setCurrentIndex(0)
            self.option_description.setText("No element options are declared.")
            return
        definition = FORMULATIONS[str(key)]
        self.option_stack.setCurrentIndex(index)
        self.option_description.setText(
            f"{definition.solver_token} ({definition.key}): {definition.description}"
        )
