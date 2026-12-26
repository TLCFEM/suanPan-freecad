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
from .commands import MATERIAL_ELASTIC2D, MATERIAL_ELASTIC3D

__all__ = [
    "ELASTIC",
    "MATERIALS",
    "MaterialLawDefinition",
    "elastic_material",
    "realization_for",
]


@dataclass(frozen=True, slots=True)
class MaterialLawDefinition:
    """A user-facing constitutive law and its solver-specific realizations."""

    key: str
    parameters: tuple[FieldDefinition, ...]
    supported_responses: tuple[str, ...]
    realizations: Mapping[str, CommandDefinition] = field(default_factory=dict)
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
            doc="0 selects plane stress, 1 selects plane strain for 2D realizations",
        ),
    ),
    supported_responses=("linear_elastic",),
    realizations={"2d": MATERIAL_ELASTIC2D, "3d": MATERIAL_ELASTIC3D},
    description="Isotropic linear-elastic material",
)

MATERIALS: dict[str, MaterialLawDefinition] = {ELASTIC.key: ELASTIC}


def realization_for(law_key: str, material_dimension: int) -> tuple[str, CommandDefinition]:
    """Return the realization key and command for a law and material dimension."""
    law = MATERIALS[law_key]
    key = f"{material_dimension}d"
    if key not in law.realizations:
        raise KeyError(f"material {law_key!r} has no {key} realization")
    return key, law.realizations[key]


def elastic_material() -> MaterialLawDefinition:
    """Return the linear-elastic catalog entry."""
    return ELASTIC
