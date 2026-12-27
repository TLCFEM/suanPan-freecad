"""Section and orientation declarations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..framework.fields import CommandDefinition, FieldDefinition, ValueType, non_negative, positive
from ..framework.units import AREA, LENGTH, millimetre
from .commands import (
    SECTION_CIRCLE2D,
    SECTION_CIRCLE3D,
    SECTION_RECTANGLE2D,
    SECTION_RECTANGLE3D,
)

__all__ = ["SECTIONS", "SHELL_THICKNESS", "SectionDefinition", "section_defaults"]


@dataclass(frozen=True, slots=True)
class SectionDefinition:
    """A section family with declared parameters and compatible kinematics.

    A section either contributes parameters to the element command (thickness, truss area) or is
    emitted as a standalone solver section command. In the latter case ``command`` is set and
    ``material_reference`` names the field carrying the owning material tag; the section is split
    into one solver object per distinct material used by its cells.
    """

    key: str
    parameters: tuple[FieldDefinition, ...]
    default_parameters: Mapping[str, object] = field(default_factory=dict)
    compatible_families: tuple[str, ...] = ()
    description: str = ""
    default_is_approximation: bool = False
    command: CommandDefinition | None = None
    material_reference: str | None = None

    def parameter(self, key: str) -> FieldDefinition:
        """Return the parameter declaration named *key*."""
        for declaration in self.parameters:
            if declaration.key == key:
                return declaration
        raise KeyError(f"section {self.key!r} has no parameter {key!r}")

    def resolve_parameters(
        self, parameters: Mapping[str, object]
    ) -> tuple[Mapping[str, object], tuple[str, ...]]:
        """Merge defaults into *parameters* and validate the result."""
        resolved: dict[str, object] = {}
        problems: list[str] = []
        known = {declaration.key for declaration in self.parameters}
        for name in parameters:
            if name not in known:
                problems.append(f"unknown parameter {name!r}")
        for declaration in self.parameters:
            if declaration.key in parameters:
                value = parameters[declaration.key]
            elif declaration.key in self.default_parameters:
                value = self.default_parameters[declaration.key]
            elif declaration.required:
                problems.append(f"required parameter {declaration.key!r} is missing")
                continue
            else:
                continue
            problems.extend(declaration.validate(value))
            resolved[declaration.key] = value
        return resolved, tuple(problems)

    @property
    def emits_command(self) -> bool:
        """Return whether this family is emitted as a standalone solver section."""
        return self.command is not None


SHELL_THICKNESS = SectionDefinition(
    key="shell_thickness",
    parameters=(
        FieldDefinition(
            "thickness",
            ValueType.QUANTITY,
            LENGTH,
            validators=(non_negative,),
        ),
    ),
    default_parameters={"thickness": millimetre.quantity(1.0)},
    compatible_families=("membrane", "shell"),
    description="Constant shell or membrane thickness",
    default_is_approximation=True,
)

TRUSS_AREA = SectionDefinition(
    key="truss_area",
    parameters=(
        FieldDefinition(
            "area",
            ValueType.QUANTITY,
            AREA,
            validators=(positive,),
        ),
    ),
    compatible_families=("truss",),
    description="Truss cross-sectional area",
)

RECTANGLE_2D = SectionDefinition(
    key="rectangle_2d",
    parameters=(
        FieldDefinition("width", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        FieldDefinition("height", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        FieldDefinition("int_pt", ValueType.INTEGER, required=False, default=6),
        FieldDefinition("eccentricity", ValueType.REAL, required=False, default=0.0),
    ),
    default_parameters={"int_pt": 6, "eccentricity": 0.0},
    compatible_families=("beam",),
    description="Rectangular planar beam section",
    command=SECTION_RECTANGLE2D,
    material_reference="material",
)

CIRCLE_2D = SectionDefinition(
    key="circle_2d",
    parameters=(
        FieldDefinition("radius", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        FieldDefinition("int_pt", ValueType.INTEGER, required=False, default=6),
        FieldDefinition("eccentricity", ValueType.REAL, required=False, default=0.0),
    ),
    default_parameters={"int_pt": 6, "eccentricity": 0.0},
    compatible_families=("beam",),
    description="Circular planar beam section",
    command=SECTION_CIRCLE2D,
    material_reference="material",
)

RECTANGLE_3D = SectionDefinition(
    key="rectangle_3d",
    parameters=(
        FieldDefinition("width", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        FieldDefinition("height", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        FieldDefinition("int_pt", ValueType.INTEGER, required=False, default=6),
        FieldDefinition("eccentricity_a", ValueType.REAL, required=False, default=0.0),
        FieldDefinition("eccentricity_b", ValueType.REAL, required=False, default=0.0),
    ),
    default_parameters={"int_pt": 6, "eccentricity_a": 0.0, "eccentricity_b": 0.0},
    compatible_families=("beam",),
    description="Rectangular spatial beam section",
    command=SECTION_RECTANGLE3D,
    material_reference="material",
)

CIRCLE_3D = SectionDefinition(
    key="circle_3d",
    parameters=(
        FieldDefinition("radius", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        FieldDefinition("int_pt", ValueType.INTEGER, required=False, default=6),
        FieldDefinition("eccentricity_y", ValueType.REAL, required=False, default=0.0),
        FieldDefinition("eccentricity_z", ValueType.REAL, required=False, default=0.0),
    ),
    default_parameters={"int_pt": 6, "eccentricity_y": 0.0, "eccentricity_z": 0.0},
    compatible_families=("beam",),
    description="Circular spatial beam section",
    command=SECTION_CIRCLE3D,
    material_reference="material",
)

SECTIONS: dict[str, SectionDefinition] = {
    section.key: section
    for section in (
        SHELL_THICKNESS,
        TRUSS_AREA,
        RECTANGLE_2D,
        CIRCLE_2D,
        RECTANGLE_3D,
        CIRCLE_3D,
    )
}


def section_defaults(section_key: str) -> Mapping[str, object]:
    """Return the declared default parameters of a section family."""
    return SECTIONS[section_key].default_parameters
