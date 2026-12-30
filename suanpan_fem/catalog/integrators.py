"""Solver integrator declarations and their parameter fields.

An integrator is declared as the suanPan ``integrator`` command that creates it.  The command's
fields after the deterministic tag are its parameters, so additional parameters can be carried by
the catalog, validated during lowering, and exposed by host adapters without changing the
framework.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from ..framework.fields import (
    REQUIRED,
    CommandDefinition,
    FieldDefinition,
    ValueType,
    positive,
    range_validator,
)

__all__ = [
    "DEFAULT_INTEGRATOR",
    "GSSSS_OPTIMAL",
    "GSSSS_U0",
    "GSSSS_V0",
    "INTEGRATORS",
    "INTEGRATOR_KEYS",
    "INTEGRATOR_TYPES",
    "NEWMARK",
    "IntegratorDefinition",
]

IntegratorValidator = Callable[[Mapping[str, object]], tuple[str, ...]]


@dataclass(frozen=True, slots=True)
class IntegratorDefinition:
    """A solver integrator command together with its declared parameters."""

    key: str
    command: CommandDefinition
    description: str = ""
    implicit: bool = True
    validators: tuple[IntegratorValidator, ...] = ()

    @property
    def solver_token(self) -> str:
        """Return the suanPan integrator type token."""
        return self.command.tokens[-1]

    @property
    def parameters(self) -> tuple[FieldDefinition, ...]:
        """Return the parameter declarations in positional order."""
        return tuple(item for item in self.command.fields if item.key != "tag")

    @property
    def parameter_names(self) -> tuple[str, ...]:
        """Return the names of the declared parameters."""
        return tuple(item.key for item in self.parameters)

    def parameter(self, key: str) -> FieldDefinition:
        """Return the parameter declaration named *key*."""
        for declaration in self.parameters:
            if declaration.key == key:
                return declaration
        raise KeyError(f"integrator {self.key!r} has no parameter {key!r}")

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


def _integrator_command(
    key: str,
    solver_token: str,
    fields: tuple[FieldDefinition, ...],
) -> CommandDefinition:
    return CommandDefinition(
        key=key,
        tokens=("integrator", solver_token),
        tag_namespace="integrator",
        fields=(FieldDefinition("tag", ValueType.INTEGER), *fields),
    )


_NEWMARK = IntegratorDefinition(
    key="newmark",
    command=_integrator_command(
        "integrator.newmark",
        "Newmark",
        (
            FieldDefinition(
                "alpha",
                ValueType.REAL,
                required=False,
                default=0.25,
                validators=(positive,),
                doc="Newmark alpha parameter",
            ),
            FieldDefinition(
                "beta",
                ValueType.REAL,
                required=False,
                default=0.5,
                validators=(positive,),
                doc="Newmark beta parameter",
            ),
        ),
    ),
    description="Newmark average-acceleration time integrator",
)

_GSSSS_UNIT = range_validator(0.0, 1.0)
_GSSSS_PARAMETERS = (
    FieldDefinition(
        "r1",
        ValueType.REAL,
        validators=(_GSSSS_UNIT,),
        doc="First generalized spectral radius parameter",
    ),
    FieldDefinition(
        "r2",
        ValueType.REAL,
        validators=(_GSSSS_UNIT,),
        doc="Second generalized spectral radius parameter",
    ),
    FieldDefinition(
        "r3",
        ValueType.REAL,
        validators=(_GSSSS_UNIT,),
        doc="Third generalized spectral radius parameter",
    ),
)

_GSSSS_U0 = IntegratorDefinition(
    key="gssss_u0",
    command=_integrator_command("integrator.gssss_u0", "GSSSSU0", _GSSSS_PARAMETERS),
    description="Generalized-stress/strain time integrator, U0 scheme",
)

_GSSSS_V0 = IntegratorDefinition(
    key="gssss_v0",
    command=_integrator_command("integrator.gssss_v0", "GSSSSV0", _GSSSS_PARAMETERS),
    description="Generalized-stress/strain time integrator, V0 scheme",
)

_GSSSS_OPTIMAL = IntegratorDefinition(
    key="gssss_optimal",
    command=_integrator_command(
        "integrator.gssss_optimal",
        "GSSSSOptimal",
        (
            FieldDefinition(
                "radius",
                ValueType.REAL,
                required=False,
                default=0.5,
                validators=(_GSSSS_UNIT,),
                doc="Optimal spectral radius",
            ),
        ),
    ),
    description="Generalized-stress/strain time integrator, optimal scheme",
)

NEWMARK = _NEWMARK
GSSSS_U0 = _GSSSS_U0
GSSSS_V0 = _GSSSS_V0
GSSSS_OPTIMAL = _GSSSS_OPTIMAL

INTEGRATORS: dict[str, IntegratorDefinition] = {
    definition.key: definition for definition in (NEWMARK, GSSSS_U0, GSSSS_V0, GSSSS_OPTIMAL)
}
INTEGRATOR_KEYS = tuple(INTEGRATORS)
INTEGRATOR_TYPES = INTEGRATOR_KEYS
"""Integrator keys exposed by host solver objects."""

DEFAULT_INTEGRATOR = NEWMARK.key
