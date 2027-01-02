"""Solver integrator declarations and their parameter fields.

An integrator is declared as the suanPan ``integrator`` command that creates it.  The command's
fields after the deterministic tag are its parameters, so additional parameters can be carried by
the catalog, validated during lowering, and exposed by host adapters without changing the
framework.
"""

from __future__ import annotations

from dataclasses import dataclass

from ..framework.fields import (
    CommandDefinition,
    FieldDefinition,
    ValueType,
    positive,
    range_validator,
)
from .parameters import ParameterizedDefinition, ParameterValidator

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

IntegratorValidator = ParameterValidator


@dataclass(frozen=True, slots=True)
class IntegratorDefinition(ParameterizedDefinition):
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


NEWMARK = IntegratorDefinition(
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

GSSSS_U0 = IntegratorDefinition(
    key="gssss_u0",
    command=_integrator_command("integrator.gssss_u0", "GSSSSU0", _GSSSS_PARAMETERS),
    description="Generalized-stress/strain time integrator, U0 scheme",
)

GSSSS_V0 = IntegratorDefinition(
    key="gssss_v0",
    command=_integrator_command("integrator.gssss_v0", "GSSSSV0", _GSSSS_PARAMETERS),
    description="Generalized-stress/strain time integrator, V0 scheme",
)

GSSSS_OPTIMAL = IntegratorDefinition(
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

INTEGRATORS: dict[str, IntegratorDefinition] = {
    definition.key: definition for definition in (NEWMARK, GSSSS_U0, GSSSS_V0, GSSSS_OPTIMAL)
}
INTEGRATOR_KEYS = tuple(INTEGRATORS)
INTEGRATOR_TYPES = INTEGRATOR_KEYS
"""Integrator keys exposed by host solver objects."""

DEFAULT_INTEGRATOR = NEWMARK.key
