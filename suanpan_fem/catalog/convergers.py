"""Solver converger declarations for scalar convergence tests.

Each declaration describes one non-combining suanPan ``converger`` command. Logic convergers
that combine other converger tags are intentionally not declared. Most tests share the
``tolerance iteration print_flag`` shape; ``FixedNumber`` only takes ``iteration print_flag``.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..framework.fields import (
    CommandDefinition,
    FieldDefinition,
    ValueType,
    non_negative,
    positive,
)

__all__ = [
    "ABS_DISP",
    "ABS_ERROR",
    "ABS_INCRE_ACC",
    "ABS_INCRE_DISP",
    "ABS_INCRE_ENERGY",
    "ABS_RESIDUAL",
    "CONVERGERS",
    "CONVERGER_TYPES",
    "DEFAULT_CONVERGER",
    "FIXED_NUMBER",
    "REL_DISP",
    "REL_ERROR",
    "REL_INCRE_ACC",
    "REL_INCRE_DISP",
    "REL_INCRE_ENERGY",
    "REL_RESIDUAL",
    "ConvergerDefinition",
]


@dataclass(frozen=True, slots=True)
class ConvergerDefinition:
    """A scalar solver converger command and its solver token."""

    key: str
    command: CommandDefinition
    description: str = ""

    @property
    def solver_token(self) -> str:
        """Return the suanPan converger type token."""
        return self.command.tokens[-1]

    @property
    def field_names(self) -> tuple[str, ...]:
        """Return the declared command field keys, including the tag."""
        return self.command.field_names

    @property
    def has_tolerance(self) -> bool:
        """Return whether this converger accepts a tolerance field."""
        return "tolerance" in self.command.field_names


def _command(key: str, token: str, *, tolerance: bool) -> CommandDefinition:
    fields: list[FieldDefinition] = [
        FieldDefinition("tag", ValueType.INTEGER),
    ]
    if tolerance:
        fields.append(
            FieldDefinition("tolerance", ValueType.REAL, validators=(positive,)),
        )
    fields.extend(
        (
            FieldDefinition("iteration", ValueType.INTEGER, validators=(positive,)),
            FieldDefinition("print_flag", ValueType.INTEGER, validators=(non_negative,)),
        )
    )
    command_key = (
        "analysis.converger" if key == "RelIncreDisp" else f"analysis.converger.{key.lower()}"
    )
    return CommandDefinition(
        key=command_key,
        tokens=("converger", token),
        tag_namespace="converger",
        fields=tuple(fields),
    )


def _default_converger(key: str, token: str, description: str) -> ConvergerDefinition:
    return ConvergerDefinition(
        key=key,
        command=_command(key, token, tolerance=True),
        description=description,
    )


ABS_RESIDUAL = _default_converger(
    "AbsResidual",
    "AbsResidual",
    "Absolute residual norm convergence test",
)

REL_RESIDUAL = _default_converger(
    "RelResidual",
    "RelResidual",
    "Relative residual norm convergence test",
)

ABS_INCRE_DISP = _default_converger(
    "AbsIncreDisp",
    "AbsIncreDisp",
    "Absolute incremental displacement convergence test",
)

REL_INCRE_DISP = _default_converger(
    "RelIncreDisp",
    "RelIncreDisp",
    "Relative incremental displacement convergence test",
)

ABS_INCRE_ACC = _default_converger(
    "AbsIncreAcc",
    "AbsIncreAcc",
    "Absolute incremental acceleration convergence test",
)

REL_INCRE_ACC = _default_converger(
    "RelIncreAcc",
    "RelIncreAcc",
    "Relative incremental acceleration convergence test",
)

ABS_DISP = _default_converger(
    "AbsDisp",
    "AbsDisp",
    "Absolute displacement convergence test",
)

REL_DISP = _default_converger(
    "RelDisp",
    "RelDisp",
    "Relative displacement convergence test",
)

ABS_ERROR = _default_converger(
    "AbsError",
    "AbsError",
    "Absolute error convergence test",
)

REL_ERROR = _default_converger(
    "RelError",
    "RelError",
    "Relative error convergence test",
)

ABS_INCRE_ENERGY = _default_converger(
    "AbsIncreEnergy",
    "AbsIncreEnergy",
    "Absolute incremental energy convergence test",
)

REL_INCRE_ENERGY = _default_converger(
    "RelIncreEnergy",
    "RelIncreEnergy",
    "Relative incremental energy convergence test",
)

FIXED_NUMBER = ConvergerDefinition(
    key="FixedNumber",
    command=_command("FixedNumber", "FixedNumber", tolerance=False),
    description="Fixed iteration count convergence test",
)

CONVERGERS: dict[str, ConvergerDefinition] = {
    definition.key: definition
    for definition in (
        ABS_RESIDUAL,
        REL_RESIDUAL,
        ABS_INCRE_DISP,
        REL_INCRE_DISP,
        ABS_INCRE_ACC,
        REL_INCRE_ACC,
        ABS_DISP,
        REL_DISP,
        ABS_ERROR,
        REL_ERROR,
        ABS_INCRE_ENERGY,
        REL_INCRE_ENERGY,
        FIXED_NUMBER,
    )
}
CONVERGER_TYPES = tuple(CONVERGERS)
"""Converger keys in suanPan parser order, exposed by host solver objects."""

DEFAULT_CONVERGER = REL_INCRE_DISP.key
