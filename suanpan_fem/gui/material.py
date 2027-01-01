"""Catalog-driven material-law selection and parameter editor."""

from __future__ import annotations

import math
from collections.abc import Sequence

from PySide6 import QtCore, QtWidgets

from ..catalog.materials import MATERIALS, MaterialLawDefinition
from ..framework.fields import REQUIRED, FieldDefinition, ValueType
from ..framework.units import (
    DENSITY,
    PRESSURE,
    Quantity,
    Unit,
    format_number,
    kilogram_per_cubic_metre,
    megapascal,
)

__all__ = ["MaterialSelectionWidget", "materials_for_solver"]

_PARAMETER_LABELS = {
    "young_modulus": "Young's modulus",
    "poissons_ratio": "Poisson's ratio",
    "density": "Density",
    "yield_stress": "Yield stress",
    "hardening_ratio": "Hardening ratio",
    "beta": "Hardening beta",
    "crack_stress": "Crack stress",
    "crush_stress": "Crush stress",
    "crack_energy": "Crack energy",
    "crush_energy": "Crush energy",
    "tension_hardening": "Tension hardening",
    "compression_hardening": "Compression hardening",
    "tension_stiffness_ratio": "Tension stiffness ratio",
    "compression_stiffness_ratio": "Compression stiffness ratio",
    "dilatancy": "Dilatancy",
    "biaxial_ratio": "Biaxial strength ratio",
    "stiffness_recovery": "Stiffness recovery",
    "bulk_modulus": "Bulk modulus",
    "a10": "C10 / a10",
    "a01": "C01 / a01",
    "a0": "Deviatoric constants (C10, C20, ...)",
    "a1": "Volumetric stiffnesses (K1, K2, ...)",
}

_DISPLAY_UNITS: dict[object, Unit] = {
    PRESSURE: megapascal,
    DENSITY: kilogram_per_cubic_metre,
}

_FREECAD_UNITS: dict[object, str] = {
    PRESSURE: "Pa",
    DENSITY: "kg/m^3",
}


def materials_for_solver(solver: object) -> tuple[object, ...]:
    """Return material objects belonging to the analysis that owns *solver*."""
    document = getattr(solver, "Document", None)
    if document is None:
        return ()
    objects = list(getattr(document, "Objects", ()) or ())
    found: list[object] = []
    seen: set[str] = set()

    def add(obj: object) -> None:
        name = str(getattr(obj, "Name", id(obj)))
        if name not in seen:
            seen.add(name)
            found.append(obj)

    for analysis in objects:
        group = tuple(getattr(analysis, "Group", ()) or ())
        if not any(member is solver for member in group):
            continue
        for member in group:
            is_material = getattr(member, "isDerivedFrom", lambda _kind: False)
            if is_material("App::MaterialObject"):
                add(member)
    return tuple(found)


def _described_choice(
    choices: Sequence[tuple[str, str, str]],
) -> QtWidgets.QComboBox:
    """Return a combo box showing each material token, key, and description."""
    combo = QtWidgets.QComboBox()
    for value, label, description in choices:
        text = f"{label} - {description}" if description else label
        combo.addItem(text, value)
        index = combo.count() - 1
        combo.setItemData(index, description, QtCore.Qt.ItemDataRole.ToolTipRole)
    return combo


def _material_choices() -> tuple[tuple[str, str, str], ...]:
    """Return material-law choices in catalog order."""
    return tuple(
        (key, f"{definition.solver_token} ({key})", definition.description)
        for key, definition in MATERIALS.items()
    )


def _default_label(declaration: FieldDefinition) -> str:
    """Return a human-readable parameter name without units or markers."""
    return _PARAMETER_LABELS.get(declaration.key, declaration.key.replace("_", " ").capitalize())


def _parameter_label(declaration: FieldDefinition) -> str:
    """Return a readable form label for a material parameter declaration."""
    label = _default_label(declaration)
    unit = _DISPLAY_UNITS.get(declaration.dimension)
    if unit is not None and declaration.value_type in (
        ValueType.QUANTITY,
        ValueType.QUANTITY_LIST,
    ):
        label = f"{label} ({unit.symbol})"
    if declaration.required:
        label += " *"
    return label


def _parameter_tooltip(definition: MaterialLawDefinition, declaration: FieldDefinition) -> str:
    """Return a tooltip describing a material parameter field."""
    parts = [declaration.doc or f"Catalog parameter {declaration.key!r}"]
    unit = _DISPLAY_UNITS.get(declaration.dimension)
    if unit is not None and declaration.value_type in (
        ValueType.QUANTITY,
        ValueType.QUANTITY_LIST,
    ):
        parts.append(f"Enter values in {unit.symbol}; explicit units are also accepted.")
    if declaration.default is not REQUIRED and declaration.default is not None:
        parts.append(f"Default: {_format_value(declaration, declaration.default)}.")
    if not declaration.required:
        parts.append("Optional.")
    if definition.requires_nlgeom:
        parts.append("This law requires nonlinear geometry (nlgeom).")
    return " ".join(parts)


def _format_display_number(value: float) -> str:
    """Format a display value while removing unit-conversion round-off noise."""
    return format_number(float(f"{value:.15g}"))


def _format_quantity(value: Quantity) -> str:
    """Format a quantity in its user-facing display unit."""
    unit = _DISPLAY_UNITS.get(value.dimension)
    if unit is not None:
        return _format_display_number(unit.value_of(value))
    return _format_display_number(value.value)


def _format_value(declaration: FieldDefinition, value: object) -> str:
    """Format one parameter value for an editor."""
    if value is REQUIRED or value is None:
        return ""
    if isinstance(value, Quantity):
        return _format_quantity(value)
    if declaration.value_type is ValueType.QUANTITY_LIST and isinstance(value, tuple | list):
        return ", ".join(
            _format_quantity(item) if isinstance(item, Quantity) else str(item) for item in value
        )
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int | float):
        return format_number(value)
    return str(value)


def _parse_float(text: str, label: str) -> float:
    """Parse a finite real number."""
    try:
        number = float(text)
    except ValueError as error:
        raise ValueError(f"{label} must be a finite number") from error
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return number


def _parse_quantity(text: str, declaration: FieldDefinition, label: str) -> Quantity:
    """Parse a quantity in its display unit or with an explicit unit."""
    raw = text.strip()
    if not raw:
        raise ValueError(f"{label} is required")
    has_unit = any(character.isalpha() for character in raw)
    if has_unit:
        unit_text = _FREECAD_UNITS.get(declaration.dimension, "")
        if not unit_text:
            raise ValueError(f"{label} must be a unitless number")
        try:
            import FreeCAD

            value = float(FreeCAD.Units.Quantity(raw).getValueAs(unit_text))
        except Exception as error:
            raise ValueError(f"{label} must be a quantity") from error
    else:
        value = _parse_float(raw, label)
        unit = _DISPLAY_UNITS.get(declaration.dimension)
        if unit is not None:
            value *= unit.factor
    if declaration.dimension is not None:
        return Quantity(value, declaration.dimension)
    return Quantity(value)


def _split_quantity_list(text: str) -> list[str]:
    """Split a quantity list on commas, semicolons, or newlines."""
    parts = [
        part.strip()
        for part in text.replace(";", ",").replace("\n", ",").split(",")
        if part.strip()
    ]
    if len(parts) == 1 and " " in parts[0]:
        pieces = parts[0].split()
        if len(pieces) > 1 and all(_is_number(piece) for piece in pieces):
            return pieces
    return parts


def _parse_field(
    declaration: FieldDefinition,
    text: str,
) -> object:
    """Parse and validate one edited material parameter value."""
    label = _default_label(declaration)
    raw = text.strip()
    if not raw:
        if declaration.required:
            raise ValueError(f"{label} is required")
        return None
    kind = declaration.value_type
    if kind is ValueType.QUANTITY:
        return _parse_quantity(raw, declaration, label)
    if kind is ValueType.QUANTITY_LIST:
        parts = _split_quantity_list(raw)
        values = tuple(_parse_quantity(part, declaration, label) for part in parts)
        if not values:
            raise ValueError(f"{label} must not be empty")
        return values
    if kind is ValueType.REAL:
        return _parse_float(raw, label)
    if kind is ValueType.INTEGER:
        try:
            return int(raw)
        except ValueError as error:
            raise ValueError(f"{label} must be an integer") from error
    if kind is ValueType.FLAG:
        lowered = raw.lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
        raise ValueError(f"{label} must be true or false")
    return raw


def _is_number(text: str) -> bool:
    """Return whether *text* is a finite numeric token."""
    try:
        value = float(text)
    except ValueError:
        return False
    return math.isfinite(value)


class _ChoiceEditor(QtWidgets.QComboBox):
    """Combo box storing a material field's declared choice values."""

    def __init__(self, choices: tuple[object, ...]) -> None:
        super().__init__()
        for choice in choices:
            self.addItem(str(choice), choice)

    def set_value(self, value: object) -> None:
        """Select *value*, matching its text when necessary."""
        index = self.findData(value)
        if index < 0:
            index = self.findText(str(value))
        if index >= 0:
            self.setCurrentIndex(index)

    def value(self) -> object:
        """Return the selected choice value."""
        return self.currentData()


class MaterialSelectionWidget(QtWidgets.QWidget):
    """Select a material law and edit its catalog-declared parameters."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        self._materials: tuple[object, ...] = ()
        self._loading_material = False
        self._pending_values: dict[str, str] = {}
        self._accepted: tuple[object, str, dict[str, object]] | None = None
        self._editors: dict[str, dict[str, QtWidgets.QWidget]] = {}
        self._pages: dict[str, QtWidgets.QWidget] = {}

        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(form)

        self.material_combo = QtWidgets.QComboBox()
        self.material_combo.setToolTip("FreeCAD material object whose constitutive law is edited")
        self.material_combo.currentIndexChanged.connect(self._material_changed)
        form.addRow("Material", self.material_combo)

        self.material_law = _described_choice(_material_choices())
        self.material_law.setToolTip("Constitutive law written to the material's MaterialLaw entry")
        self.material_law.currentIndexChanged.connect(self._law_changed)
        form.addRow("Material law", self.material_law)

        self.material_description = QtWidgets.QLabel()
        self.material_description.setWordWrap(True)
        form.addRow(self.material_description)

        self.material_parameter_stack = QtWidgets.QStackedWidget()
        self.parameter_stack = self.material_parameter_stack
        form.addRow("Parameters", self.material_parameter_stack)

        self.material_hint = QtWidgets.QLabel(
            "Parameter values are stored on the selected FreeCAD material object and converted "
            "to SI during extraction. Required fields are marked with *."
        )
        self.material_hint.setWordWrap(True)
        form.addRow(self.material_hint)
        layout.addStretch(1)

        self._build_pages()
        self.set_materials(())
        self._law_changed(self.material_law.currentIndex())

    @property
    def material_editors(self) -> dict[str, dict[str, QtWidgets.QWidget]]:
        """Return parameter editors keyed by material law and parameter name."""
        return self._editors

    @property
    def parameter_values(self) -> dict[str, object]:
        """Return the validated parameters of the currently selected material law."""
        return self.parameter_values_for_selected_law()

    def _build_pages(self) -> None:
        """Create one parameter page for every catalog material law."""
        for key, definition in MATERIALS.items():
            page = QtWidgets.QWidget()
            page_form = QtWidgets.QFormLayout(page)
            page_form.setFieldGrowthPolicy(
                QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow
            )
            editors: dict[str, QtWidgets.QWidget] = {}
            for declaration in definition.user_parameters:
                editor = self._make_editor(declaration)
                editor.setToolTip(_parameter_tooltip(definition, declaration))
                editors[declaration.key] = editor
                page_form.addRow(_parameter_label(declaration), editor)
            if not editors:
                page_form.addRow(QtWidgets.QLabel("This material law has no parameters."))
            self._editors[key] = editors
            self._reset_page(key)
            self._pages[key] = page
            self.material_parameter_stack.addWidget(page)

    def _make_editor(self, declaration: FieldDefinition) -> QtWidgets.QWidget:
        """Create the editor matching a material parameter declaration."""
        if declaration.value_type is ValueType.FLAG:
            return QtWidgets.QCheckBox()
        if declaration.value_type is ValueType.CHOICE or declaration.choices:
            return _ChoiceEditor(tuple(declaration.choices))
        return QtWidgets.QLineEdit()

    def _reset_page(self, key: str) -> None:
        """Populate a law page with catalog defaults."""
        definition = MATERIALS[key]
        for declaration in definition.user_parameters:
            editor = self._editors[key][declaration.key]
            value = declaration.default
            if value is REQUIRED:
                value = None
            self._set_editor_value(editor, declaration, value)

    def _set_editor_value(
        self,
        editor: QtWidgets.QWidget,
        declaration: FieldDefinition,
        value: object,
    ) -> None:
        """Set one editor's value from a parsed parameter value."""
        if isinstance(editor, _ChoiceEditor):
            if value is not None:
                editor.set_value(value)
        elif isinstance(editor, QtWidgets.QCheckBox):
            if isinstance(value, str):
                editor.setChecked(value.strip().lower() in {"1", "true", "yes", "on"})
            else:
                editor.setChecked(bool(value) if value is not None else False)
        elif isinstance(editor, QtWidgets.QLineEdit):
            editor.setText(_format_value(declaration, value))

    def _editor_text(
        self,
        editor: QtWidgets.QWidget,
        declaration: FieldDefinition,
    ) -> tuple[object, str]:
        """Return an editor's raw value and its formatted text."""
        if isinstance(editor, _ChoiceEditor):
            value = editor.value()
            return value, str(value)
        if isinstance(editor, QtWidgets.QCheckBox):
            value = editor.isChecked()
            return value, "1" if value else "0"
        if isinstance(editor, QtWidgets.QLineEdit):
            return editor.text(), editor.text()
        raise ValueError(f"parameter {declaration.key!r} has an unsupported editor")

    def set_materials(
        self,
        materials: Sequence[object],
        selected: object | None = None,
    ) -> None:
        """Populate the material selector and load the selected object."""
        self._materials = tuple(materials)
        self._loading_material = True
        try:
            self._pending_values.clear()
            self.material_combo.clear()
            for material in self._materials:
                label = str(
                    getattr(material, "Label", None) or getattr(material, "Name", "material")
                )
                name = str(getattr(material, "Name", ""))
                text = f"{label} ({name})" if name and name != label else label
                self.material_combo.addItem(text, material)
            if not self._materials:
                self.material_combo.addItem("No material object in this analysis", None)
                self.material_combo.setEnabled(False)
                self.material_law.setEnabled(False)
                self.material_parameter_stack.setEnabled(False)
                self._load_material(None)
            else:
                self.material_combo.setEnabled(True)
                self.material_law.setEnabled(True)
                self.material_parameter_stack.setEnabled(True)
                target = selected if selected in self._materials else self._materials[0]
                index = self._materials.index(target)
                self.material_combo.setCurrentIndex(index)
                self._load_material(target)
        finally:
            self._loading_material = False
        self._law_changed(self.material_law.currentIndex())

    def _material_changed(self, index: int) -> None:
        """Load the parameters of the selected material object."""
        if self._loading_material or index < 0:
            return
        material = self.material_combo.itemData(index)
        self._loading_material = True
        try:
            self._pending_values.clear()
            self._load_material(material)
        finally:
            self._loading_material = False
        self._law_changed(self.material_law.currentIndex())

    def _load_material(self, material: object | None) -> None:
        """Load a material object's existing law and parameters into the editors."""
        if material is None:
            self._select_law("linear_elastic")
            for key in MATERIALS:
                self._reset_page(key)
            self.material_description.setText(
                "Add a material object to this analysis to edit its constitutive law."
            )
            return
        try:
            from ..adapters.freecad.materials import read_material_definition

            law_key, parameters = read_material_definition(material)
        except Exception:
            law_key, parameters = "linear_elastic", {}
        if law_key not in MATERIALS:
            law_key, parameters = "linear_elastic", {}
        self._select_law(law_key)
        for key in MATERIALS:
            self._reset_page(key)
        definition = MATERIALS[law_key]
        for declaration in definition.user_parameters:
            if declaration.key in parameters:
                editor = self._editors[law_key][declaration.key]
                self._set_editor_value(
                    editor,
                    declaration,
                    parameters[declaration.key],
                )

    def _select_law(self, key: str) -> None:
        """Select *key* in the law combo."""
        index = self.material_law.findData(key)
        if index < 0:
            index = 0
        self.material_law.setCurrentIndex(index)

    def _remember_current_values(self) -> None:
        """Remember current parameter text so shared fields survive a law switch."""
        index = self.material_law.currentIndex()
        if index < 0:
            return
        key = str(self.material_law.itemData(index))
        definition = MATERIALS.get(key)
        if definition is None:
            return
        editors = self._editors.get(key, {})
        for declaration in definition.user_parameters:
            editor = editors.get(declaration.key)
            if editor is None:
                continue
            _raw, text = self._editor_text(editor, declaration)
            if text.strip():
                self._pending_values[declaration.key] = text.strip()

    def _law_changed(self, index: int) -> None:
        """Show the parameter page for the selected material law."""
        if index < 0:
            return
        if not self._loading_material:
            self._remember_current_values()
        key = str(self.material_law.itemData(index))
        self.material_parameter_stack.setCurrentIndex(index)
        definition = MATERIALS.get(key)
        if definition is None:
            self.material_description.setText(f"Unknown material law {key!r}.")
            return
        if not self._materials:
            self.material_description.setText(
                "Add a material object to this analysis to edit its constitutive law."
            )
            return
        details = [definition.description] if definition.description else []
        dimensions = ", ".join(sorted(definition.realizations)) or "none"
        details.append(f"Solver token: {definition.solver_token}; dimensions: {dimensions}.")
        if definition.requires_nlgeom:
            details.append(
                "Requires geometrically nonlinear kinematics; enable Nonlinear geometry "
                "on the Element selection tab."
            )
        self.material_description.setText(" ".join(details))
        if not self._loading_material:
            editors = self._editors.get(key, {})
            for declaration in definition.user_parameters:
                editor = editors.get(declaration.key)
                pending = self._pending_values.get(declaration.key)
                if editor is None or pending is None:
                    continue
                self._set_editor_value(editor, declaration, pending)

    def selected_law(self) -> str:
        """Return the selected material law key."""
        index = self.material_law.currentIndex()
        return str(self.material_law.itemData(index))

    def selected_material(self) -> object | None:
        """Return the selected FreeCAD material object, if any."""
        index = self.material_combo.currentIndex()
        if index < 0:
            return None
        return self.material_combo.itemData(index)

    def has_material(self) -> bool:
        """Return whether the widget is editing an existing material object."""
        return self.selected_material() is not None

    def parameter_values_for_selected_law(self) -> dict[str, object]:
        """Parse and validate the visible law parameters."""
        key = self.selected_law()
        definition = MATERIALS[key]
        editors = self._editors[key]
        values: dict[str, object] = {}
        for declaration in definition.user_parameters:
            editor = editors[declaration.key]
            raw, text = self._editor_text(editor, declaration)
            if isinstance(editor, (_ChoiceEditor, QtWidgets.QCheckBox)):
                value = raw
            else:
                if not text.strip() and not declaration.required:
                    continue
                value = _parse_field(declaration, text)
            problems = declaration.validate(value)
            if problems:
                raise ValueError("; ".join(problems))
            values[declaration.key] = value
        problems = definition.validate_parameters(values)
        if problems:
            raise ValueError("; ".join(problems))
        return values

    def accept_values(self) -> tuple[object, str, dict[str, object]] | None:
        """Validate and retain the edited material definition for :meth:`apply`."""
        material = self.selected_material()
        if material is None:
            self._accepted = None
            return None
        law_key = self.selected_law()
        values = self.parameter_values_for_selected_law()
        self._accepted = (material, law_key, values)
        return self._accepted

    def accepted_material_values(self) -> tuple[object, str, dict[str, object]] | None:
        """Return the last accepted material definition, if any."""
        if self._accepted is None:
            return None
        material, law_key, values = self._accepted
        return material, law_key, dict(values)

    def apply(self) -> None:
        """Write the accepted material definition to the FreeCAD material object."""
        accepted = self._accepted
        if accepted is None:
            if self.selected_material() is None:
                return
            accepted = self.accept_values()
            if accepted is None:
                return
        material, law_key, values = accepted
        from ..adapters.freecad.materials import write_material_definition

        write_material_definition(material, law_key, values)
