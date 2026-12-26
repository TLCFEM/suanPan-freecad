"""Section and orientation declarations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..framework.fields import FieldDefinition, ValueType, non_negative
from ..framework.units import LENGTH, millimetre

__all__ = ["SECTIONS", "SHELL_THICKNESS", "SectionDefinition", "section_defaults"]


@dataclass(frozen=True, slots=True)
class SectionDefinition:
    """A section family with declared parameters and compatible kinematics."""

    key: str
    parameters: tuple[FieldDefinition, ...]
    default_parameters: Mapping[str, object] = field(default_factory=dict)
    compatible_families: tuple[str, ...] = ()
    description: str = ""
    default_is_approximation: bool = False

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

SECTIONS: dict[str, SectionDefinition] = {SHELL_THICKNESS.key: SHELL_THICKNESS}


def section_defaults(section_key: str) -> Mapping[str, object]:
    """Return the declared default parameters of a section family."""
    return SECTIONS[section_key].default_parameters
