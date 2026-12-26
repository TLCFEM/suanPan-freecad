"""Boundary-condition and load declarations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from ..framework.fields import CommandDefinition
from .commands import CLOAD_COMMAND, DISPLACEMENT_COMMAND, FIX_COMMAND

__all__ = [
    "CONDITIONS",
    "DOF_TOKEN",
    "FIXED",
    "NODAL_FORCE",
    "PRESCRIBED_DISPLACEMENT",
    "SURFACE_PRESSURE",
    "ConditionDefinition",
    "dof_token",
]

DOF_TOKEN: Mapping[str, str] = {
    "UX": "1",
    "UY": "2",
    "UZ": "3",
    "ROTX": "4",
    "ROTY": "5",
    "ROTZ": "6",
}


@dataclass(frozen=True, slots=True)
class ConditionDefinition:
    """A condition family and the solver command used to lower it."""

    key: str
    command: CommandDefinition
    description: str = ""


FIXED = ConditionDefinition(
    key="fixed",
    command=FIX_COMMAND,
    description="Fixed support",
)

PRESCRIBED_DISPLACEMENT = ConditionDefinition(
    key="prescribed_displacement",
    command=DISPLACEMENT_COMMAND,
    description="Prescribed nodal displacement or rotation",
)

NODAL_FORCE = ConditionDefinition(
    key="nodal_force",
    command=CLOAD_COMMAND,
    description="Concentrated nodal force",
)

SURFACE_PRESSURE = ConditionDefinition(
    key="surface_pressure",
    command=CLOAD_COMMAND,
    description="Uniform facet pressure lowered to equivalent nodal forces",
)

CONDITIONS: dict[str, ConditionDefinition] = {
    condition.key: condition
    for condition in (FIXED, PRESCRIBED_DISPLACEMENT, NODAL_FORCE, SURFACE_PRESSURE)
}


def dof_token(dof: str) -> str:
    """Return the suanPan degree-of-freedom token for a framework DOF name."""
    try:
        return DOF_TOKEN[dof]
    except KeyError as error:
        raise KeyError(f"unsupported degree of freedom {dof!r}") from error
