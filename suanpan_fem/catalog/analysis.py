"""Analysis procedures, controls, and output-request declarations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..framework.fields import CommandDefinition, FieldDefinition, ValueType
from .commands import STEP_STATIC_COMMAND

__all__ = [
    "ANALYSES",
    "LINEAR_STATIC",
    "AnalysisDefinition",
    "ControlDefinition",
]


@dataclass(frozen=True, slots=True)
class ControlDefinition:
    """A solver-control command with a declared explicit default."""

    key: str
    command: CommandDefinition
    default: Mapping[str, object] = field(default_factory=dict)
    description: str = ""


@dataclass(frozen=True, slots=True)
class AnalysisDefinition:
    """An analysis procedure expressed as catalog commands."""

    key: str
    procedure: str
    step_command: CommandDefinition
    controls: tuple[ControlDefinition, ...]
    analyze_command: CommandDefinition
    exit_command: CommandDefinition
    description: str = ""


FIXED_STEP_SIZE = ControlDefinition(
    key="fixed_step_size",
    command=CommandDefinition(
        key="analysis.set_fixed_step_size",
        tokens=("set", "fixed_step_size"),
        tag_namespace=None,
        fields=(FieldDefinition("value", ValueType.REAL),),
    ),
    default={"value": 1.0},
    description="Fixed pseudo-time step size",
)

INI_STEP_SIZE = ControlDefinition(
    key="ini_step_size",
    command=CommandDefinition(
        key="analysis.set_ini_step_size",
        tokens=("set", "ini_step_size"),
        tag_namespace=None,
        fields=(FieldDefinition("value", ValueType.REAL),),
    ),
    default={"value": 1.0},
    description="Initial pseudo-time step size",
)

SPARSE_STORAGE = ControlDefinition(
    key="sparse_mat",
    command=CommandDefinition(
        key="analysis.set_sparse_mat",
        tokens=("set", "sparse_mat"),
        tag_namespace=None,
        fields=(FieldDefinition("value", ValueType.FLAG),),
    ),
    default={"value": True},
    description=(
        "Assemble and factorise the system matrix in sparse form; the default banded "
        "LAPACK storage fails to solve larger three-dimensional meshes"
    ),
)

CONVERGER = ControlDefinition(
    key="converger",
    command=CommandDefinition(
        key="analysis.converger",
        tokens=("converger", "RelIncreDisp"),
        tag_namespace="converger",
        fields=(
            FieldDefinition("tag", ValueType.INTEGER),
            FieldDefinition("tolerance", ValueType.REAL),
            FieldDefinition("iteration", ValueType.INTEGER),
            FieldDefinition("print_flag", ValueType.INTEGER),
        ),
    ),
    default={"tolerance": 1.0e-10, "iteration": 20, "print_flag": 1},
    description="Relative incremental displacement convergence test",
)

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
    procedure="static",
    step_command=STEP_STATIC_COMMAND,
    controls=(FIXED_STEP_SIZE, INI_STEP_SIZE, SPARSE_STORAGE, CONVERGER),
    analyze_command=ANALYZE_COMMAND,
    exit_command=EXIT_COMMAND,
    description="Linear static analysis using the default linear integrator",
)

ANALYSES: dict[str, AnalysisDefinition] = {LINEAR_STATIC.key: LINEAR_STATIC}
