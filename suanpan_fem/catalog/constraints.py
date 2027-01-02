"""Generic constraint declarations and their parameter fields.

A constraint is declared as the suanPan command that creates it.  Its command fields after the
deterministic tag and optional amplitude reference are its generic parameters, so additional
constraint types can be carried by the catalog, validated during lowering, and exposed by host
adapters without changing the framework.  Fields listed in :attr:`ConstraintDefinition.term_fields`
contain ``(node, dof, weight)`` terms whose node identifiers are resolved to allocated node tags
during compilation.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..framework.fields import (
    CommandDefinition,
    FieldDefinition,
)
from .commands import MPC_COMMAND
from .parameters import ParameterizedDefinition, ParameterValidator

__all__ = [
    "CONSTRAINTS",
    "CONSTRAINT_KEYS",
    "CONSTRAINT_TYPES",
    "MPC",
    "MULTIPOINT",
    "ConstraintDefinition",
    "ConstraintValidator",
]

ConstraintValidator = ParameterValidator


@dataclass(frozen=True, slots=True)
class ConstraintDefinition(ParameterizedDefinition):
    """A solver constraint command together with its declared generic parameters."""

    key: str
    command: CommandDefinition
    description: str = ""
    amplitude_field: str | None = "amplitude"
    term_fields: tuple[str, ...] = ()
    validators: tuple[ConstraintValidator, ...] = ()

    @property
    def solver_token(self) -> str:
        """Return the suanPan constraint type token."""
        return self.command.tokens[-1]

    @property
    def parameters(self) -> tuple[FieldDefinition, ...]:
        """Return parameter declarations in positional order."""
        excluded = {"tag"}
        if self.amplitude_field is not None:
            excluded.add(self.amplitude_field)
        return tuple(item for item in self.command.fields if item.key not in excluded)


MPC = ConstraintDefinition(
    key="mpc",
    command=MPC_COMMAND,
    description="Multipoint linear constraint between weighted nodal degrees of freedom",
    amplitude_field="amplitude",
    term_fields=("terms",),
)

MULTIPOINT = MPC

CONSTRAINTS: dict[str, ConstraintDefinition] = {MPC.key: MPC}
CONSTRAINT_KEYS = tuple(CONSTRAINTS)
CONSTRAINT_TYPES = CONSTRAINT_KEYS
"""Constraint keys exposed by generic host constraint objects."""
