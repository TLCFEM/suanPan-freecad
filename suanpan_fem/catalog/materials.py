"""Constitutive-law declarations and solver realizations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..framework.fields import (
    CommandDefinition,
    FieldDefinition,
    ValueType,
    range_validator,
)
from ..framework.units import DENSITY, PRESSURE
from .commands import (
    MATERIAL_ELASTIC1D,
    MATERIAL_ELASTIC3D,
    MATERIAL_PLANE_STRAIN,
    MATERIAL_PLANE_STRESS,
)

__all__ = [
    "ELASTIC",
    "MATERIALS",
    "MaterialLawDefinition",
    "MaterialRealization",
]


@dataclass(frozen=True, slots=True)
class MaterialRealization:
    """A solver material realized by a dimension-specific model and optional stress wrapper."""

    model_command: CommandDefinition
    wrapper_parameter: str | None = None
    wrapper_commands: Mapping[int, CommandDefinition] = field(default_factory=dict)
    reference_field: str = "material"

    @property
    def is_wrapped(self) -> bool:
        """Return whether the realization emits a wrapper around its model command."""
        return bool(self.wrapper_commands)

    def underlying_key(self, material_id: str) -> str:
        """Return the deterministic material tag key for the underlying model."""
        return f"{material_id}:model" if self.is_wrapped else material_id

    def wrapper_for(
        self,
        law: MaterialLawDefinition,
        parameters: Mapping[str, object],
    ) -> CommandDefinition | None:
        """Return the wrapper command selected by *parameters*, if any."""
        if self.wrapper_parameter is None:
            return None
        declaration = law.parameter(self.wrapper_parameter)
        selected = parameters.get(self.wrapper_parameter, declaration.default)
        return self.wrapper_commands.get(selected)


@dataclass(frozen=True, slots=True)
class MaterialLawDefinition:
    """A user-facing constitutive law and its solver-specific realizations."""

    key: str
    parameters: tuple[FieldDefinition, ...]
    supported_responses: tuple[str, ...]
    realizations: Mapping[str, MaterialRealization] = field(default_factory=dict)
    description: str = ""

    def parameter(self, key: str) -> FieldDefinition:
        """Return the parameter declaration named *key*."""
        for declaration in self.parameters:
            if declaration.key == key:
                return declaration
        raise KeyError(f"material {self.key!r} has no parameter {key!r}")

    def validate_parameters(self, parameters: Mapping[str, object]) -> tuple[str, ...]:
        """Validate supplied parameters and return human-readable problems."""
        problems: list[str] = []
        known = {declaration.key for declaration in self.parameters}
        for name in parameters:
            if name not in known:
                problems.append(f"unknown parameter {name!r}")
        for declaration in self.parameters:
            value = parameters.get(declaration.key, declaration.default)
            problems.extend(declaration.validate(value))
        return tuple(problems)


ELASTIC = MaterialLawDefinition(
    key="linear_elastic",
    parameters=(
        FieldDefinition("young_modulus", ValueType.QUANTITY, PRESSURE),
        FieldDefinition(
            "poissons_ratio",
            ValueType.REAL,
            validators=(range_validator(-1.0, 0.5),),
        ),
        FieldDefinition(
            "density",
            ValueType.QUANTITY,
            DENSITY,
            required=False,
            default=None,
        ),
        FieldDefinition(
            "plane_type",
            ValueType.INTEGER,
            required=False,
            default=0,
            choices=(0, 1),
            doc="0 selects the plane-stress wrapper, 1 selects the plane-strain wrapper "
            "for 2D formulations",
        ),
    ),
    supported_responses=("linear_elastic",),
    realizations={
        "1d": MaterialRealization(model_command=MATERIAL_ELASTIC1D),
        "2d": MaterialRealization(
            model_command=MATERIAL_ELASTIC3D,
            wrapper_parameter="plane_type",
            wrapper_commands={
                0: MATERIAL_PLANE_STRESS,
                1: MATERIAL_PLANE_STRAIN,
            },
        ),
        "3d": MaterialRealization(model_command=MATERIAL_ELASTIC3D),
    },
    description="Isotropic linear-elastic material",
)

MATERIALS: dict[str, MaterialLawDefinition] = {ELASTIC.key: ELASTIC}
