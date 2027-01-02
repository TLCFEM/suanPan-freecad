"""Modal dialog for editing suanPan analysis and solver settings."""

from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from ..catalog.analysis import ANALYSIS_TYPES
from ..catalog.convergers import CONVERGER_TYPES, CONVERGERS, DEFAULT_CONVERGER
from ..catalog.formulations import FORMULATIONS
from ..catalog.integrators import DEFAULT_INTEGRATOR, INTEGRATOR_TYPES, INTEGRATORS
from ..catalog.outputs import OUTPUT_DEFINITIONS, OUTPUT_GROUPS
from ..framework.fields import ValueType
from ..framework.units import format_number
from .element import ElementOptionsWidget
from .material import MaterialSelectionWidget, materials_for_solver

__all__ = ["AnalysisSettingsDialog", "SolverSettingsDialog"]

MODEL_SPACES = ("3D", "plane stress", "plane strain")
LINE_BEHAVIORS = ("beam", "truss")
MEMBRANE_FORMULATIONS = (
    "default",
    *sorted(key for key in FORMULATIONS if key.startswith("membrane.")),
)
EIGEN_MODE_TYPES = ("S", "L")
MODEL_SPACE_DESCRIPTIONS = {
    "3D": "Volume meshes use solid elements; face meshes use shell elements",
    "plane stress": "Planar face meshes use 2D membrane elements in plane stress",
    "plane strain": "Planar face meshes use 2D membrane elements in plane strain",
}
LINE_BEHAVIOR_DESCRIPTIONS = {
    "beam": "Two-node beams with rotational degrees of freedom",
    "truss": "Two-node trusses carrying axial force only",
}
DEFAULT_MEMBRANE_DESCRIPTION = (
    "Automatic membrane selection: triangular meshes use CP3, quadrilateral meshes use CP4"
)

_DEFAULTS: dict[str, object] = {
    "AnalysisType": ANALYSIS_TYPES[0],
    "ModelSpace": MODEL_SPACES[0],
    "LineBehavior": LINE_BEHAVIORS[0],
    "MembraneFormulation": MEMBRANE_FORMULATIONS[0],
    "nlgeom": False,
    "ElementParameters": {},
    "StepTime": 1.0,
    "FixedStepSize": False,
    "InitialStepSize": 0.0,
    "MinimumStepSize": 1.0e-8,
    "MaximumStepSize": 0.0,
    "MaxSubsteps": 1000,
    "SparseMatrix": False,
    "SymmetricMatrix": False,
    "ConvergerType": DEFAULT_CONVERGER,
    "ConvergenceTolerance": 1.0e-10,
    "MaxIterations": 20,
    "ConvergerPrint": True,
    "Executable": "",
    "Output": "U,S",
    "KeepResults": True,
    "EigenModeCount": 4,
    "EigenModeType": "S",
    "Integrator": DEFAULT_INTEGRATOR,
    "IntegratorParameters": {},
}


def _set_choice(combo: QtWidgets.QComboBox, value: object) -> None:
    """Select *value* in a combo box, falling back to the first choice."""
    index = combo.findData(value)
    if index < 0:
        index = combo.findText(str(value))
    combo.setCurrentIndex(index if index >= 0 else 0)


def _choice(choices: tuple[str, ...]) -> QtWidgets.QComboBox:
    """Return a combo box containing *choices* as both text and data."""
    combo = QtWidgets.QComboBox()
    for choice in choices:
        combo.addItem(str(choice), str(choice))
    return combo


def _described_choice(
    choices: tuple[tuple[str, str, str], ...],
) -> QtWidgets.QComboBox:
    """Return a combo box showing each choice's name, token, and short description."""
    combo = QtWidgets.QComboBox()
    for value, label, description in choices:
        text = f"{label} - {description}" if description else label
        combo.addItem(text, value)
        index = combo.count() - 1
        combo.setItemData(index, description, QtCore.Qt.ItemDataRole.ToolTipRole)
    return combo


def _model_space_choices() -> tuple[tuple[str, str, str], ...]:
    """Return model-space choices with short descriptions."""
    return tuple((choice, choice, MODEL_SPACE_DESCRIPTIONS[choice]) for choice in MODEL_SPACES)


def _line_behavior_choices() -> tuple[tuple[str, str, str], ...]:
    """Return line-behavior choices with short descriptions."""
    return tuple((choice, choice, LINE_BEHAVIOR_DESCRIPTIONS[choice]) for choice in LINE_BEHAVIORS)


def _membrane_formulation_choices() -> tuple[tuple[str, str, str], ...]:
    """Return membrane formulation choices with element token and short description."""
    choices: list[tuple[str, str, str]] = [("default", "default", DEFAULT_MEMBRANE_DESCRIPTION)]
    for key in MEMBRANE_FORMULATIONS[1:]:
        definition = FORMULATIONS[key]
        choices.append(
            (
                key,
                f"{definition.solver_token} ({key})",
                definition.description,
            )
        )
    return tuple(choices)


def _text_field(value: object, tooltip: str = "") -> QtWidgets.QLineEdit:
    """Return a line edit initialized with *value*."""
    editor = QtWidgets.QLineEdit()
    editor.setText(_text_value(value))
    if tooltip:
        editor.setToolTip(tooltip)
    return editor


def _text_value(value: object) -> str:
    """Format a scalar property value for a line edit."""
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int | float):
        return format_number(value)
    return str(value)


def _parse_number(editor: QtWidgets.QLineEdit, label: str) -> float:
    """Parse a finite numeric field."""
    text = editor.text().strip()
    try:
        number = float(text)
    except ValueError as error:
        raise ValueError(f"{label} must be a finite number") from error
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return number


def _parse_integer(editor: QtWidgets.QLineEdit, label: str) -> int:
    """Parse an integer field."""
    text = editor.text().strip()
    try:
        return int(text)
    except ValueError as error:
        raise ValueError(f"{label} must be an integer") from error


def _parse_parameter_value(text: str, declaration: object) -> object | None:
    """Parse one integrator parameter value according to its catalog declaration."""
    kind = getattr(declaration, "value_type", None)
    if kind is ValueType.INTEGER:
        try:
            return int(text)
        except ValueError:
            return None
    if kind is ValueType.REAL:
        try:
            value = float(text)
        except ValueError:
            return None
        return value if math.isfinite(value) else None
    if kind is ValueType.FLAG:
        token = text.strip().lower()
        if token in {"true", "1", "yes", "on"}:
            return True
        if token in {"false", "0", "no", "off"}:
            return False
        return None
    if kind in (ValueType.TEXT, ValueType.KEYWORD, ValueType.CHOICE):
        return text
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) else None


class _ParameterEditor(QtWidgets.QWidget):
    """Two-column key/value table for dynamic integrator parameters."""

    def __init__(self, parent: QtWidgets.QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.table = QtWidgets.QTableWidget(0, 2, self)
        self.table.setHorizontalHeaderLabels(["Parameter", "Value"])
        self.table.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.AllEditTriggers)
        layout.addWidget(self.table)

        buttons = QtWidgets.QHBoxLayout()
        add_button = QtWidgets.QPushButton("Add parameter")
        add_button.clicked.connect(self._add_parameter)
        buttons.addWidget(add_button)
        remove_button = QtWidgets.QPushButton("Remove selected")
        remove_button.clicked.connect(self._remove_parameters)
        buttons.addWidget(remove_button)
        buttons.addStretch(1)
        layout.addLayout(buttons)

    def set_parameters(self, parameters: object) -> None:
        """Populate the table from a parameter mapping."""
        self.table.setRowCount(0)
        if not isinstance(parameters, Mapping):
            return
        for name, value in parameters.items():
            self._append_row(str(name), str(value))

    def _append_row(self, name: str, value: str) -> None:
        row = self.table.rowCount()
        self.table.insertRow(row)
        self.table.setItem(row, 0, QtWidgets.QTableWidgetItem(name))
        self.table.setItem(row, 1, QtWidgets.QTableWidgetItem(value))

    def _add_parameter(self) -> None:
        self._append_row("", "")
        row = self.table.rowCount() - 1
        self.table.setCurrentCell(row, 0)
        self.table.editItem(self.table.item(row, 0))

    def _remove_parameters(self) -> None:
        rows = sorted(
            {index.row() for index in self.table.selectionModel().selectedRows()},
            reverse=True,
        )
        if not rows and self.table.rowCount():
            rows = [self.table.rowCount() - 1]
        for row in rows:
            self.table.removeRow(row)

    def _cell_text(self, row: int, column: int) -> str:
        item = self.table.item(row, column)
        return "" if item is None else item.text().strip()

    def parameters(self) -> dict[str, str]:
        """Return the edited parameter mapping, validating names and duplicates."""
        result: dict[str, str] = {}
        for row in range(self.table.rowCount()):
            name = self._cell_text(row, 0)
            value = self._cell_text(row, 1)
            if not name and not value:
                continue
            if not name:
                raise ValueError(f"integrator parameter row {row + 1} needs a name")
            if not value:
                raise ValueError(f"integrator parameter {name!r} needs a value")
            key = name.lower()
            if key in result:
                raise ValueError(f"integrator parameter {key!r} is repeated")
            result[key] = value
        return result


class AnalysisSettingsDialog(QtWidgets.QDialog):
    """Layered modal editor for the suanPan solver object's settings.

    The dialog presents the workflow tiers as tabs: analysis procedure, element selection,
    material selection, step control, matrix storage, convergence, dynamic integration, eigen
    extraction, and execution/output. Tabs that do not apply to the selected analysis procedure
    are hidden. Accepted solver settings are stored on the solver object and material-law
    settings on the selected analysis material object through :meth:`apply`.
    """

    def __init__(
        self,
        solver: object,
        parent: QtWidgets.QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._solver = solver
        self._tabs: dict[str, QtWidgets.QWidget] = {}
        self._values: dict[str, object] = {}
        self._integrator_parameters: dict[str, str] = {}
        self._material_values: tuple[object, str, dict[str, object]] | None = None
        label = getattr(solver, "Label", None) or getattr(solver, "Name", "solver")
        self.setWindowTitle(f"Analysis settings - {label}")
        self.setModal(True)
        self.resize(640, 540)
        self._build_ui()
        self._populate(solver)
        self._analysis_type_changed()

    def _build_ui(self) -> None:
        layout = QtWidgets.QVBoxLayout(self)
        self.tabs = QtWidgets.QTabWidget(self)
        layout.addWidget(self.tabs, 1)

        self._build_analysis_page()
        self._build_element_page()
        self._build_material_page()
        self._build_step_page()
        self._build_storage_page()
        self._build_convergence_page()
        self._build_dynamic_page()
        self._build_eigen_page()
        self._build_output_page()

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self._accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _add_page(
        self, key: str, title: str, *, expand: bool = False
    ) -> tuple[QtWidgets.QWidget, QtWidgets.QFormLayout]:
        page = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(page)
        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        layout.addLayout(form)
        if not expand:
            layout.addStretch(1)
        self._tabs[key] = page
        self.tabs.addTab(page, title)
        return page, form

    def _build_analysis_page(self) -> None:
        _page, form = self._add_page("analysis", "Analysis")
        self.analysis_type = _choice(ANALYSIS_TYPES)
        self.analysis_type.setToolTip("Analysis procedure executed by suanPan")
        self.analysis_type.currentIndexChanged.connect(self._analysis_type_changed)
        form.addRow("Analysis type", self.analysis_type)

        hint = QtWidgets.QLabel(
            "The analysis type controls which step, convergence, dynamic, and eigen tabs "
            "are available."
        )
        hint.setWordWrap(True)
        form.addRow(hint)

    def _build_element_page(self) -> None:
        _page, form = self._add_page("element", "Element selection")

        self.model_space = _described_choice(_model_space_choices())
        self.model_space.setToolTip(
            "Geometric model space: 3D uses solids for volume meshes and shells for face meshes"
        )
        form.addRow("Model space", self.model_space)

        self.line_behavior = _described_choice(_line_behavior_choices())
        self.line_behavior.setToolTip(
            "Interpret line elements as beams with rotational degrees of freedom or as trusses"
        )
        form.addRow("Line behavior", self.line_behavior)

        self.membrane_formulation = _described_choice(_membrane_formulation_choices())
        self.membrane_formulation.setToolTip(
            "Element formulation for planar face meshes in plane stress or plane strain"
        )
        self.membrane_formulation.currentIndexChanged.connect(self._membrane_formulation_changed)
        form.addRow("Membrane formulation", self.membrane_formulation)

        self.element_options = ElementOptionsWidget()
        self.element_parameters_editor = self.element_options
        form.addRow("Element options", self.element_options)

        self.nlgeom = QtWidgets.QCheckBox("Use geometrically nonlinear kinematics")
        self.nlgeom.setToolTip(
            "Enabled uses nonlinear kinematics; disabled runs linear small-strain analysis"
        )
        form.addRow("Nonlinear geometry", self.nlgeom)

        hint = QtWidgets.QLabel(
            "Element choices follow the mesh topology and model space. Alternative membrane "
            "formulations apply to planar face meshes; nonlinear geometry is shared by every "
            "selected element. Formulation options override catalog defaults only where needed."
        )
        hint.setWordWrap(True)
        form.addRow(hint)

    def _build_material_page(self) -> None:
        _page, form = self._add_page("material", "Material selection", expand=True)
        self.material_selection = MaterialSelectionWidget()
        self.material_editor = self.material_selection
        self.material_combo = self.material_selection.material_combo
        self.material_law = self.material_selection.material_law
        self.material_description = self.material_selection.material_description
        self.material_parameter_stack = self.material_selection.material_parameter_stack
        self._material_editors = self.material_selection.material_editors
        form.addRow(self.material_selection)

    def _build_step_page(self) -> None:
        _page, form = self._add_page("step", "Step control")
        self.step_time = _text_field(
            _DEFAULTS["StepTime"],
            "Analysis step period in seconds (suanPan pseudo-time for a static step)",
        )
        form.addRow("Step time (s)", self.step_time)

        self.fixed_step_size = QtWidgets.QCheckBox("Use a constant step size")
        self.fixed_step_size.setToolTip("Use a constant step size instead of adaptive substepping")
        form.addRow("Fixed step size", self.fixed_step_size)

        self.initial_step_size = _text_field(
            _DEFAULTS["InitialStepSize"],
            "Initial step size in seconds; zero follows the step time",
        )
        form.addRow("Initial step size (s)", self.initial_step_size)

        self.minimum_step_size = _text_field(
            _DEFAULTS["MinimumStepSize"],
            "Smallest step size in seconds before the analysis aborts",
        )
        form.addRow("Minimum step size (s)", self.minimum_step_size)

        self.maximum_step_size = _text_field(
            _DEFAULTS["MaximumStepSize"],
            "Largest step size in seconds; zero follows the step time",
        )
        form.addRow("Maximum step size (s)", self.maximum_step_size)

        self.max_substeps = _text_field(
            _DEFAULTS["MaxSubsteps"],
            "Maximum number of substeps in one analysis step",
        )
        form.addRow("Maximum substeps", self.max_substeps)

        hint = QtWidgets.QLabel(
            "An initial or maximum step size of zero follows the step time. The minimum step "
            "size must be positive."
        )
        hint.setWordWrap(True)
        form.addRow(hint)

    def _build_storage_page(self) -> None:
        _page, form = self._add_page("storage", "Storage")
        storage = QtWidgets.QGroupBox("Matrix storage")
        storage_layout = QtWidgets.QVBoxLayout(storage)
        self.sparse_matrix = QtWidgets.QCheckBox("Sparse matrix storage")
        self.sparse_matrix.setToolTip(
            "Use sparse matrix storage; disabled uses dense banded storage"
        )
        storage_layout.addWidget(self.sparse_matrix)
        self.symmetric_matrix = QtWidgets.QCheckBox("Symmetric matrix storage")
        self.symmetric_matrix.setToolTip("Store only the symmetric part of the system matrix")
        storage_layout.addWidget(self.symmetric_matrix)
        form.addRow(storage)

        hint = QtWidgets.QLabel(
            "Unchecked sparse storage uses a dense banded matrix. Symmetric storage applies to "
            "both sparse and dense storage families."
        )
        hint.setWordWrap(True)
        form.addRow(hint)

    def _build_convergence_page(self) -> None:
        _page, form = self._add_page("convergence", "Convergence")
        self.converger_type = _choice(CONVERGER_TYPES)
        self.converger_type.setToolTip("Scalar convergence test used between iterations")
        self.converger_type.currentIndexChanged.connect(self._converger_changed)
        form.addRow("Converger type", self.converger_type)

        self.converger_description = QtWidgets.QLabel()
        self.converger_description.setWordWrap(True)
        form.addRow(self.converger_description)

        self.convergence_tolerance = _text_field(
            _DEFAULTS["ConvergenceTolerance"],
            "Convergence test tolerance",
        )
        form.addRow("Tolerance", self.convergence_tolerance)
        self.max_iterations = _text_field(
            _DEFAULTS["MaxIterations"],
            "Maximum iterations per substep",
        )
        form.addRow("Maximum iterations", self.max_iterations)
        self.converger_print = QtWidgets.QCheckBox("Print convergence for every iteration")
        self.converger_print.setToolTip("Print convergence information for every iteration")
        form.addRow("Print iterations", self.converger_print)

        hint = QtWidgets.QLabel(
            "Logic convergers that combine several converger tags are not supported here."
        )
        hint.setWordWrap(True)
        form.addRow(hint)

    def _build_dynamic_page(self) -> None:
        _page, form = self._add_page("dynamic", "Dynamic")
        self.integrator = _choice(INTEGRATOR_TYPES)
        self.integrator.setToolTip("Time integrator for a dynamic analysis")
        self.integrator.currentIndexChanged.connect(self._integrator_changed)
        form.addRow("Integrator", self.integrator)

        self.integrator_description = QtWidgets.QLabel()
        self.integrator_description.setWordWrap(True)
        form.addRow(self.integrator_description)

        self.integrator_parameters_editor = _ParameterEditor()
        form.addRow("Parameters", self.integrator_parameters_editor)
        hint = QtWidgets.QLabel(
            "Add only parameters that override the integrator defaults. Leave the table empty "
            "to use every default parameter."
        )
        hint.setWordWrap(True)
        form.addRow(hint)

    def _build_eigen_page(self) -> None:
        _page, form = self._add_page("eigen", "Eigen")
        self.eigen_mode_count = _text_field(
            _DEFAULTS["EigenModeCount"],
            "Number of eigenpairs requested by a frequency analysis",
        )
        form.addRow("Mode count", self.eigen_mode_count)
        self.eigen_mode_type = _choice(EIGEN_MODE_TYPES)
        self.eigen_mode_type.setToolTip(
            "Eigenvalue target: S for smallest magnitude, L for largest magnitude"
        )
        form.addRow("Mode type", self.eigen_mode_type)
        hint = QtWidgets.QLabel("S selects smallest-magnitude modes; L selects largest-magnitude.")
        hint.setWordWrap(True)
        form.addRow(hint)

    def _build_output_page(self) -> None:
        _page, form = self._add_page("output", "Execution and output", expand=True)
        executable = QtWidgets.QWidget()
        executable_layout = QtWidgets.QHBoxLayout(executable)
        executable_layout.setContentsMargins(0, 0, 0, 0)
        self.executable = QtWidgets.QLineEdit()
        self.executable.setPlaceholderText(
            "Path to the suanPan executable; empty searches the environment and PATH"
        )
        browse = QtWidgets.QPushButton("Browse...")
        browse.clicked.connect(self._browse_executable)
        executable_layout.addWidget(self.executable, 1)
        executable_layout.addWidget(browse)
        form.addRow("Executable", executable)

        self.output = QtWidgets.QTableWidget(len(OUTPUT_DEFINITIONS) + len(OUTPUT_GROUPS), 3)
        self._output_rows: dict[str, int] = {}
        self.output.setHorizontalHeaderLabels(["Record", "Token", "Description"])
        self.output.verticalHeader().hide()
        self.output.horizontalHeader().setStretchLastSection(True)
        self.output.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.output.setAlternatingRowColors(True)
        row = 0
        for title, fields in OUTPUT_GROUPS.items():
            header = QtWidgets.QTableWidgetItem(title)
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            header.setBackground(self.output.palette().button())
            header.setForeground(self.output.palette().buttonText())
            header.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
            self.output.setSpan(row, 0, 1, 3)
            self.output.setItem(row, 0, header)
            row += 1
            for field in fields:
                self._output_rows[field.key] = row
                toggle = QtWidgets.QTableWidgetItem()
                if field.key == "U":
                    toggle.setFlags(toggle.flags() & ~QtCore.Qt.ItemFlag.ItemIsEnabled)
                    toggle.setToolTip("Required for FreeCAD mechanical results")
                description = QtWidgets.QTableWidgetItem(field.description)
                if field.material_laws:
                    description.setToolTip(
                        "Supported material laws: " + ", ".join(field.material_laws)
                    )
                self.output.setItem(row, 0, toggle)
                self.output.setItem(row, 1, QtWidgets.QTableWidgetItem(field.key))
                self.output.setItem(row, 2, description)
                row += 1
        self.output.resizeColumnsToContents()
        self.output.resizeRowsToContents()
        self.output.setMinimumHeight(260)
        form.addRow(self.output)

        self.keep_results = QtWidgets.QCheckBox("Keep results from earlier runs")
        self.keep_results.setToolTip("Retain result objects from earlier runs in the analysis")
        form.addRow("Result retention", self.keep_results)

    def _populate(self, solver: object) -> None:
        def value(name: str) -> object:
            return getattr(solver, name, _DEFAULTS[name])

        _set_choice(self.analysis_type, value("AnalysisType"))
        _set_choice(self.model_space, value("ModelSpace"))
        _set_choice(self.line_behavior, value("LineBehavior"))
        _set_choice(self.membrane_formulation, value("MembraneFormulation"))
        self.nlgeom.setChecked(bool(value("nlgeom")))
        self.element_options.set_parameters(value("ElementParameters"))
        self._membrane_formulation_changed()
        self.material_selection.set_materials(materials_for_solver(solver))

        for editor, name in (
            (self.step_time, "StepTime"),
            (self.initial_step_size, "InitialStepSize"),
            (self.minimum_step_size, "MinimumStepSize"),
            (self.maximum_step_size, "MaximumStepSize"),
            (self.max_substeps, "MaxSubsteps"),
            (self.convergence_tolerance, "ConvergenceTolerance"),
            (self.max_iterations, "MaxIterations"),
            (self.eigen_mode_count, "EigenModeCount"),
        ):
            editor.setText(_text_value(value(name)))

        self.fixed_step_size.setChecked(bool(value("FixedStepSize")))
        self.sparse_matrix.setChecked(bool(value("SparseMatrix")))
        self.symmetric_matrix.setChecked(bool(value("SymmetricMatrix")))
        _set_choice(self.converger_type, value("ConvergerType"))
        self.converger_print.setChecked(bool(value("ConvergerPrint")))
        _set_choice(self.integrator, value("Integrator"))
        self.integrator_parameters_editor.set_parameters(value("IntegratorParameters"))
        _set_choice(self.eigen_mode_type, value("EigenModeType"))
        self.executable.setText(str(value("Executable") or ""))
        selected = {
            key.strip().upper() for key in str(value("Output")).replace(";", ",").split(",")
        }
        for token, row in self._output_rows.items():
            checked = token == "U" or token in selected
            self.output.item(row, 0).setCheckState(
                QtCore.Qt.CheckState.Checked if checked else QtCore.Qt.CheckState.Unchecked
            )
        self.keep_results.setChecked(bool(value("KeepResults")))
        self._converger_changed()
        self._integrator_changed()

    def _membrane_formulation_changed(self, _index: int = -1) -> None:
        """Focus element option editing on the selected membrane formulation when possible."""
        key = str(
            self.membrane_formulation.currentData() or self.membrane_formulation.currentText()
        )
        if key != "default":
            self.element_options.select_formulation(key)

    def _browse_executable(self) -> None:
        start = self.executable.text().strip() or str(Path.home())
        selected, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            "Select suanPan executable",
            start,
            "All files (*)",
        )
        if selected:
            self.executable.setText(selected)

    def _analysis_type_changed(self, _index: int = -1) -> None:
        procedure = str(self.analysis_type.currentData() or self.analysis_type.currentText())
        self.output.setEnabled(procedure != "frequency")
        for token, row in self._output_rows.items():
            kinds = OUTPUT_DEFINITIONS[token].analysis_kinds
            self.output.setRowHidden(row, bool(kinds) and procedure not in kinds)
        visible = {
            "analysis": True,
            "element": True,
            "material": True,
            "step": procedure != "frequency",
            "storage": True,
            "convergence": procedure != "frequency",
            "dynamic": procedure == "dynamic",
            "eigen": procedure == "frequency",
            "output": True,
        }
        for key, page in self._tabs.items():
            index = self.tabs.indexOf(page)
            if hasattr(self.tabs, "setTabVisible"):
                self.tabs.setTabVisible(index, visible[key])
            else:
                self.tabs.setTabEnabled(index, visible[key])

    def _converger_changed(self, _index: int = -1) -> None:
        key = str(self.converger_type.currentData() or self.converger_type.currentText())
        definition = CONVERGERS.get(key)
        if definition is None:
            self.converger_description.setText(f"Unknown converger type {key!r}.")
            self.convergence_tolerance.setEnabled(False)
            return
        uses_tolerance = definition.has_tolerance
        self.converger_description.setText(definition.description)
        self.convergence_tolerance.setEnabled(uses_tolerance)
        self.convergence_tolerance.setToolTip(
            "Convergence test tolerance"
            if uses_tolerance
            else "FixedNumber converges by iteration count and does not use a tolerance"
        )

    def _integrator_changed(self, _index: int = -1) -> None:
        key = str(self.integrator.currentData() or self.integrator.currentText())
        definition = INTEGRATORS.get(key)
        if definition is None:
            self.integrator_description.setText(f"Unknown integrator {key!r}.")
            return
        details: list[str] = []
        if definition.description:
            details.append(definition.description)
        defaults = definition.default_parameters()
        if defaults:
            rendered = ", ".join(f"{name}={value}" for name, value in defaults.items())
            details.append(f"Defaults: {rendered}.")
        required = [
            declaration.key for declaration in definition.parameters if declaration.required
        ]
        if required:
            details.append(f"Required parameters: {', '.join(required)}.")
        self.integrator_description.setText(" ".join(details))

    def _read_settings(self) -> dict[str, object]:
        step_time = _parse_number(self.step_time, "Step time")
        initial = _parse_number(self.initial_step_size, "Initial step size")
        minimum = _parse_number(self.minimum_step_size, "Minimum step size")
        maximum = _parse_number(self.maximum_step_size, "Maximum step size")
        max_substeps = _parse_integer(self.max_substeps, "Maximum substeps")
        tolerance = _parse_number(self.convergence_tolerance, "Convergence tolerance")
        max_iterations = _parse_integer(self.max_iterations, "Maximum iterations")
        eigen_count = _parse_integer(self.eigen_mode_count, "Mode count")

        if step_time <= 0.0:
            raise ValueError("Step time must be greater than zero")
        if minimum <= 0.0:
            raise ValueError("Minimum step size must be greater than zero")
        if initial < 0.0:
            raise ValueError("Initial step size must not be negative")
        if maximum < 0.0:
            raise ValueError("Maximum step size must not be negative")
        effective_initial = step_time if initial == 0.0 else initial
        effective_maximum = step_time if maximum == 0.0 else maximum
        if minimum > effective_maximum:
            raise ValueError("Minimum step size must not exceed the maximum step size")
        if effective_initial < minimum:
            raise ValueError("Initial step size must not be smaller than the minimum step size")
        if effective_initial > effective_maximum:
            raise ValueError("Initial step size must not exceed the maximum step size")
        if max_substeps <= 0:
            raise ValueError("Maximum substeps must be greater than zero")
        if tolerance <= 0.0:
            raise ValueError("Convergence tolerance must be greater than zero")
        if max_iterations <= 0:
            raise ValueError("Maximum iterations must be greater than zero")
        if eigen_count <= 0:
            raise ValueError("Mode count must be greater than zero")

        return {
            "AnalysisType": str(self.analysis_type.currentData()),
            "ModelSpace": str(self.model_space.currentData()),
            "LineBehavior": str(self.line_behavior.currentData()),
            "MembraneFormulation": str(self.membrane_formulation.currentData()),
            "nlgeom": self.nlgeom.isChecked(),
            "ElementParameters": self.element_options.accept_values(),
            "StepTime": step_time,
            "FixedStepSize": self.fixed_step_size.isChecked(),
            "InitialStepSize": initial,
            "MinimumStepSize": minimum,
            "MaximumStepSize": maximum,
            "MaxSubsteps": max_substeps,
            "SparseMatrix": self.sparse_matrix.isChecked(),
            "SymmetricMatrix": self.symmetric_matrix.isChecked(),
            "ConvergerType": str(self.converger_type.currentData()),
            "ConvergenceTolerance": tolerance,
            "MaxIterations": max_iterations,
            "ConvergerPrint": self.converger_print.isChecked(),
            "Executable": self.executable.text().strip(),
            "Output": ",".join(
                token
                for token, row in self._output_rows.items()
                if not self.output.isRowHidden(row)
                and self.output.item(row, 0).checkState() == QtCore.Qt.CheckState.Checked
            ),
            "KeepResults": self.keep_results.isChecked(),
            "EigenModeCount": eigen_count,
            "EigenModeType": str(self.eigen_mode_type.currentData()),
            "Integrator": str(self.integrator.currentData()),
        }

    def _read_integrator_parameters(self, procedure: str) -> dict[str, str]:
        parameters = self.integrator_parameters_editor.parameters()
        if procedure != "dynamic":
            return parameters
        key = str(self.integrator.currentData())
        definition = INTEGRATORS.get(key)
        parsed: dict[str, object] = {}
        for name, text in parameters.items():
            declaration = (
                definition.parameter(name)
                if definition is not None and name in definition.parameter_names
                else None
            )
            value = _parse_parameter_value(text, declaration)
            if value is None:
                raise ValueError(f"integrator parameter {name!r} has an invalid value {text!r}")
            parsed[name] = value
        if definition is not None:
            problems = definition.validate_parameters(parsed)
            if problems:
                raise ValueError("; ".join(problems))
        return parameters

    def _accept(self) -> None:
        try:
            values = self._read_settings()
            parameters = self._read_integrator_parameters(str(values["AnalysisType"]))
            material_values = self.material_selection.accept_values()
        except ValueError as error:
            QtWidgets.QMessageBox.warning(
                self,
                "Analysis settings",
                f"The analysis settings are invalid:\n{error}",
            )
            return
        values["IntegratorParameters"] = dict(parameters)
        self._values = values
        self._integrator_parameters = dict(parameters)
        self._material_values = material_values
        self.accept()

    @property
    def values(self) -> dict[str, object]:
        """Return the validated settings accepted by the dialog."""
        return dict(self._values)

    @property
    def integrator_parameters(self) -> dict[str, str]:
        """Return the accepted dynamic integrator parameter map."""
        return dict(self._integrator_parameters)

    @property
    def material_values(self) -> tuple[object, str, dict[str, object]] | None:
        """Return the accepted material object, law key, and parameters, if any."""
        if self._material_values is None:
            return None
        material, law_key, parameters = self._material_values
        return material, law_key, dict(parameters)

    def apply(self, obj: object) -> None:
        """Store the accepted settings on a FreeCAD solver object."""
        if not self._values:
            values = self._read_settings()
            parameters = self._read_integrator_parameters(str(values["AnalysisType"]))
            values["IntegratorParameters"] = dict(parameters)
            self._values = values
            self._integrator_parameters = dict(parameters)
        for name, value in self._values.items():
            if isinstance(value, Mapping):
                setattr(obj, name, dict(value))
            else:
                setattr(obj, name, value)
        self.material_selection.apply()
        self._material_values = self.material_selection.accepted_material_values()


SolverSettingsDialog = AnalysisSettingsDialog
