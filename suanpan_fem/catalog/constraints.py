"""Generic constraint declarations and their parameter fields.

A constraint is declared as the suanPan command that creates it.  Its command fields after the
deterministic tag and optional amplitude reference are its generic parameters, so additional
constraint types can be carried by the catalog, validated during lowering, and exposed by host
adapters without changing the framework.  Fields listed in :attr:`ConstraintDefinition.term_fields`
contain ``(node, dof, weight)`` terms whose node identifiers are resolved to allocated node tags
during compilation.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ..framework.fields import (
    REQUIRED,
    CommandDefinition,
    FieldDefinition,
)
from .commands import MPC_COMMAND

__all__ = [
    "CONSTRAINTS",
    "CONSTRAINT_KEYS",
    "CONSTRAINT_TYPES",
    "MPC",
    "MULTIPOINT",
    "ConstraintDefinition",
    "ConstraintValidator",
]

ConstraintValidator = Callable[[Mapping[str, object]], tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class ConstraintDefinition:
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

    @property
    def parameter_names(self) -> tuple[str, ...]:
        """Return the names of the declared parameters."""
        return tuple(item.key for item in self.parameters)

    def parameter(self, key: str) -> FieldDefinition:
        """Return the parameter declaration named *key*."""
        for declaration in self.parameters:
            if declaration.key == key:
                return declaration
        raise KeyError(f"constraint {self.key!r} has no parameter {key!r}")

    def default_parameters(self) -> dict[str, object]:
        """Return every declared parameter that has an explicit or implicit default."""
        defaults: dict[str, object] = {}
        for declaration in self.parameters:
            if not declaration.required and declaration.default is not REQUIRED:
                defaults[declaration.key] = declaration.default
        return defaults

    def validate_parameters(self, parameters: Mapping[str, object]) -> tuple[str, ...]:
        """Validate supplied parameters and return human-readable problems."""
        problems: list[str] = []
        known = set(self.parameter_names)
        for name in parameters:
            if name not in known:
                problems.append(f"unknown parameter {name!r}")
        for declaration in self.parameters:
            if declaration.key in parameters:
                value = parameters[declaration.key]
            else:
                value = declaration.default
            for problem in declaration.validate(value):
                problems.append(problem)
        for validator in self.validators:
            problems.extend(validator(parameters))
        return tuple(problems)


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
