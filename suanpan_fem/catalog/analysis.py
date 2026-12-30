"""Analysis procedures, step settings, and solver-control declarations.

An analysis is described by the suanPan step it creates, the controls that follow the step, and
the commands that run and finish the analysis.  Controls are independent, self-describing
commands keyed by a stable name, so a new procedure can add procedure-specific controls without
changing the framework.  Time-based procedures use :attr:`AnalysisDefinition.step_time_field` to
place the step period on their step command; procedures without a time period leave it unset.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum

from ..framework.fields import CommandDefinition, FieldDefinition, ValueType, non_negative, positive
from ..framework.units import TIME, Quantity
from .commands import (
    RECORDER_MODAL_COMMAND,
    SAVE_RECORDER_COMMAND,
    STEP_DYNAMIC_COMMAND,
    STEP_FREQUENCY_COMMAND,
    STEP_STATIC_COMMAND,
)
from .integrators import DEFAULT_INTEGRATOR

__all__ = [
    "ANALYSES",
    "ANALYSIS_PROCEDURES",
    "ANALYSIS_TYPES",
    "BANDED_STORAGE",
    "CONVERGER",
    "DYNAMIC",
    "EIGEN",
    "FIXED_STEP_SIZE",
    "INI_STEP_SIZE",
    "LINEAR_STATIC",
    "MAX_STEP_SIZE",
    "MAX_SUBSTEP",
    "MIN_STEP_SIZE",
    "MODAL_RECORDER_TAG",
    "MODAL_RESULT_NAME",
    "SPARSE_STORAGE",
    "STORAGE_FORMATS",
    "STORAGE_SYMMETRIES",
    "SYMMETRIC_STORAGE",
    "AnalysisDefinition",
    "AnalysisKind",
    "AnalysisProblem",
    "AnalysisValidator",
    "ControlDefinition",
    "ControlGroup",
    "storage_controls",
]


class AnalysisKind(StrEnum):
    """The physical class of an analysis procedure."""

    STATIC = "static"
    DYNAMIC = "dynamic"
    EIGEN = "eigen"
    BUCKLING = "buckling"


class ControlGroup(StrEnum):
    """A logical group used when presenting or extending solver controls."""

    STEP = "step"
    CONVERGENCE = "convergence"
    STORAGE = "storage"


AnalysisProblem = tuple[str, str]
"""A diagnostic code and message returned by a procedure validator."""

AnalysisValidator = Callable[[Mapping[str, object]], tuple[AnalysisProblem, ...]]
"""Validate the resolved step time and control values of an analysis."""


@dataclass(frozen=True, slots=True)
class ControlDefinition:
    """A solver-control command with a declared explicit default.

    A control whose command has several fields is supplied as a mapping of field names to
    values.  A control with exactly one non-tag field, or with :attr:`value_field` set, can also
    be supplied as a scalar and the lowering stage assigns it to that field.
    """

    key: str
    command: CommandDefinition
    default: Mapping[str, object] = field(default_factory=dict)
    group: ControlGroup = ControlGroup.STEP
    value_field: str | None = None
    description: str = ""

    @property
    def field_names(self) -> tuple[str, ...]:
        """Return the solver fields controlled by this definition, excluding the tag."""
        return tuple(name for name in self.command.field_names if name != "tag")


@dataclass(frozen=True, slots=True)
class AnalysisDefinition:
    """An analysis procedure expressed as catalog commands."""

    key: str
    kind: AnalysisKind
    procedure: str
    step_command: CommandDefinition
    controls: tuple[ControlDefinition, ...]
    analyze_command: CommandDefinition
    exit_command: CommandDefinition
    step_time_field: str | None = None
    recorder_command: CommandDefinition | None = None
    recorder_values: Mapping[str, object] = field(default_factory=dict)
    save_command: CommandDefinition | None = None
    save_values: Mapping[str, object] = field(default_factory=dict)
    validators: tuple[AnalysisValidator, ...] = ()
    default_integrator: str | None = None
    description: str = ""

    def control(self, key: str) -> ControlDefinition | None:
        """Return the control named *key*, if this procedure declares it."""
        for control in self.controls:
            if control.key == key:
                return control
        return None


def _set_value_command(key: str, token: str, value_type: ValueType) -> CommandDefinition:
    return CommandDefinition(
        key=key,
        tokens=("set", token),
        tag_namespace=None,
        fields=(FieldDefinition("value", value_type),),
    )


def _step_control(
    key: str,
    token: str,
    *,
    value_type: ValueType = ValueType.REAL,
    default: object,
    validators: tuple[Callable[[object], str | None], ...] = (),
    description: str,
) -> ControlDefinition:
    field = (
        FieldDefinition("value", ValueType.QUANTITY, TIME, validators=validators)
        if value_type is ValueType.QUANTITY
        else FieldDefinition("value", value_type, validators=validators)
    )
    return ControlDefinition(
        key=key,
        command=CommandDefinition(
            key=f"analysis.set_{token}",
            tokens=("set", token),
            tag_namespace=None,
            fields=(field,),
        ),
        default={"value": default},
        group=ControlGroup.STEP,
        value_field="value",
        description=description,
    )


def _storage_control(
    key: str,
    token: str,
    *,
    default: bool,
    description: str,
) -> ControlDefinition:
    return ControlDefinition(
        key=key,
        command=_set_value_command(f"analysis.set_{token}", token, ValueType.FLAG),
        default={"value": default},
        group=ControlGroup.STORAGE,
        value_field="value",
        description=description,
    )


FIXED_STEP_SIZE = _step_control(
    "fixed_step_size",
    "fixed_step_size",
    value_type=ValueType.FLAG,
    default=False,
    description="Use a constant step size instead of adaptive substepping",
)

INI_STEP_SIZE = _step_control(
    "ini_step_size",
    "ini_step_size",
    value_type=ValueType.QUANTITY,
    default=Quantity(1.0, TIME),
    validators=(positive,),
    description="Initial pseudo-time step size",
)

MIN_STEP_SIZE = _step_control(
    "min_step_size",
    "min_step_size",
    value_type=ValueType.QUANTITY,
    default=Quantity(1.0e-8, TIME),
    validators=(positive,),
    description="Smallest pseudo-time step size before the analysis aborts",
)

MAX_STEP_SIZE = _step_control(
    "max_step_size",
    "max_step_size",
    value_type=ValueType.QUANTITY,
    default=Quantity(1.0, TIME),
    validators=(positive,),
    description="Largest pseudo-time step size used by adaptive substepping",
)

MAX_SUBSTEP = _step_control(
    "max_substep",
    "max_iteration",
    value_type=ValueType.INTEGER,
    default=1000,
    validators=(positive,),
    description="Maximum number of substeps in one analysis step",
)

SPARSE_STORAGE = _storage_control(
    "sparse_mat",
    "sparse_mat",
    default=False,
    description="Assemble and factorise the system matrix in sparse form",
)

BANDED_STORAGE = _storage_control(
    "band_mat",
    "band_mat",
    default=True,
    description="Use banded matrix storage when sparse storage is disabled",
)

SYMMETRIC_STORAGE = _storage_control(
    "symm_mat",
    "symm_mat",
    default=False,
    description="Exploit matrix symmetry when sparse and banded storage are disabled",
)

CONVERGER = ControlDefinition(
    key="converger",
    command=CommandDefinition(
        key="analysis.converger",
        tokens=("converger", "RelIncreDisp"),
        tag_namespace="converger",
        fields=(
            FieldDefinition("tag", ValueType.INTEGER),
            FieldDefinition("tolerance", ValueType.REAL, validators=(positive,)),
            FieldDefinition("iteration", ValueType.INTEGER, validators=(positive,)),
            FieldDefinition("print_flag", ValueType.INTEGER, validators=(non_negative,)),
        ),
    ),
    default={"tolerance": 1.0e-10, "iteration": 20, "print_flag": 1},
    group=ControlGroup.CONVERGENCE,
    description="Relative incremental displacement convergence test",
)

STORAGE_FORMATS = ("sparse", "dense")
"""The two storage families: sparse storage or dense (banded) storage."""

STORAGE_SYMMETRIES = ("symmetric", "asymmetric")
"""Whether the stored matrix exploits symmetry."""


def storage_controls(*, sparse: bool, symmetric: bool) -> dict[str, bool]:
    """Return the suanPan storage flags for the sparse/dense and symmetry switches.

    suanPan selects sparse storage when ``sparse_mat`` is set.  Dense storage always assumes a
    banded matrix, so ``band_mat`` is the inverse of ``sparse_mat``.  ``symm_mat`` is the
    symmetric/asymmetric switch and applies to both storage families.
    """
    return {
        "sparse_mat": sparse,
        "band_mat": not sparse,
        "symm_mat": symmetric,
    }


def _numeric(value: object) -> float | None:
    if isinstance(value, Quantity):
        return value.value
    if isinstance(value, int | float):
        return float(value)
    return None


def _validate_step_ranges(values: Mapping[str, object]) -> tuple[AnalysisProblem, ...]:
    problems: list[AnalysisProblem] = []
    step_time = _numeric(values.get("step_time"))
    minimum = _numeric(_control_value(values, "min_step_size"))
    maximum = _numeric(_control_value(values, "max_step_size"))
    initial = _numeric(_control_value(values, "ini_step_size"))
    if step_time is not None and step_time <= 0.0:
        problems.append(("lower.analysis.step_time", "the step time period must be positive"))
    if minimum is not None and maximum is not None and minimum > maximum:
        problems.append(
            ("lower.control.step_range", "the minimum step size must not exceed the maximum")
        )
    if initial is not None and minimum is not None and initial < minimum:
        problems.append(
            (
                "lower.control.step_range",
                "the initial step size must not be smaller than the minimum step size",
            )
        )
    if initial is not None and maximum is not None and initial > maximum:
        problems.append(
            (
                "lower.control.step_range",
                "the initial step size must not exceed the maximum step size",
            )
        )
    return tuple(problems)


def _control_value(values: Mapping[str, object], key: str) -> object:
    control = values.get(key)
    if isinstance(control, Mapping):
        return control.get("value")
    return control


def _validate_storage(values: Mapping[str, object]) -> tuple[AnalysisProblem, ...]:
    sparse = bool(_control_value(values, "sparse_mat"))
    banded = bool(_control_value(values, "band_mat"))
    if sparse and banded:
        return (
            (
                "lower.control.storage",
                "sparse and dense banded matrix storage are mutually exclusive",
            ),
        )
    return ()


ANALYZE_COMMAND = CommandDefinition(
    key="analysis.analyze",
    tokens=("analyze",),
    tag_namespace=None,
    ordering_group="analysis",
)

EXIT_COMMAND = CommandDefinition(
    key="analysis.exit",
    tokens=("exit",),
    tag_namespace=None,
    ordering_group="terminate",
)

LINEAR_STATIC = AnalysisDefinition(
    key="linear_static",
    kind=AnalysisKind.STATIC,
    procedure="static",
    step_command=STEP_STATIC_COMMAND,
    step_time_field="time",
    controls=(
        FIXED_STEP_SIZE,
        INI_STEP_SIZE,
        MIN_STEP_SIZE,
        MAX_STEP_SIZE,
        MAX_SUBSTEP,
        SPARSE_STORAGE,
        BANDED_STORAGE,
        SYMMETRIC_STORAGE,
        CONVERGER,
    ),
    validators=(_validate_step_ranges, _validate_storage),
    analyze_command=ANALYZE_COMMAND,
    exit_command=EXIT_COMMAND,
    description="Linear static analysis using the default linear integrator",
)

DYNAMIC = AnalysisDefinition(
    key="dynamic",
    kind=AnalysisKind.DYNAMIC,
    procedure="dynamic",
    step_command=STEP_DYNAMIC_COMMAND,
    step_time_field="time",
    controls=(
        FIXED_STEP_SIZE,
        INI_STEP_SIZE,
        MIN_STEP_SIZE,
        MAX_STEP_SIZE,
        MAX_SUBSTEP,
        SPARSE_STORAGE,
        BANDED_STORAGE,
        SYMMETRIC_STORAGE,
        CONVERGER,
    ),
    validators=(_validate_step_ranges, _validate_storage),
    analyze_command=ANALYZE_COMMAND,
    exit_command=EXIT_COMMAND,
    default_integrator=DEFAULT_INTEGRATOR,
    description="Implicit dynamic time integration",
)

MODAL_RECORDER_TAG = 1
"""Solver tag of the modal recorder, which also names its ``R<tag>-Modal.h5`` file."""

MODAL_RESULT_NAME = f"R{MODAL_RECORDER_TAG}-Modal.h5"
"""Run-relative path of the modal-recorder output."""

EIGEN = AnalysisDefinition(
    key="eigen",
    kind=AnalysisKind.EIGEN,
    procedure="frequency",
    step_command=STEP_FREQUENCY_COMMAND,
    controls=(SPARSE_STORAGE, BANDED_STORAGE, SYMMETRIC_STORAGE),
    recorder_command=RECORDER_MODAL_COMMAND,
    recorder_values={
        "tag": MODAL_RECORDER_TAG,
        "file_type": "hdf5",
        "object_type": "Modal",
        "dofs": ("U1", "U2", "U3"),
    },
    save_command=SAVE_RECORDER_COMMAND,
    save_values={"tag": MODAL_RECORDER_TAG},
    validators=(_validate_storage,),
    analyze_command=ANALYZE_COMMAND,
    exit_command=EXIT_COMMAND,
    description="Natural-frequency and mode-shape extraction",
)

ANALYSES: dict[str, AnalysisDefinition] = {
    LINEAR_STATIC.key: LINEAR_STATIC,
    EIGEN.key: EIGEN,
    DYNAMIC.key: DYNAMIC,
}

ANALYSIS_PROCEDURES: dict[str, str] = {
    analysis.procedure: analysis.key for analysis in ANALYSES.values()
}
"""Map a FreeCAD-facing analysis type to its catalog definition key."""

ANALYSIS_TYPES = tuple(ANALYSIS_PROCEDURES)
"""Analysis types exposed by the host solver object."""
