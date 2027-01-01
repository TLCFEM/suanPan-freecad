"""Constitutive-law declarations and solver realizations."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field

from ..framework.fields import (
    CommandDefinition,
    FieldDefinition,
    ValueType,
    range_validator,
)
from ..framework.units import DENSITY, PRESSURE
from .commands import (
    MATERIAL_BILINEAR_J2,
    MATERIAL_BLATZKO,
    MATERIAL_CDP,
    MATERIAL_ELASTIC1D,
    MATERIAL_ELASTIC3D,
    MATERIAL_MOONEY_RIVLIN,
    MATERIAL_PLANE_STRAIN,
    MATERIAL_PLANE_STRESS,
    MATERIAL_YEOH,
)

MaterialValidator = Callable[[Mapping[str, object]], Iterable[str]]

CONTINUUM_MECHANICS = "continuum_mechanics"

__all__ = [
    "BILINEAR_J2",
    "BLATZ_KO",
    "CDP",
    "CONTINUUM_MECHANICS",
    "ELASTIC",
    "MATERIALS",
    "MOONEY_RIVLIN",
    "YEOH",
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
    validation_rules: tuple[MaterialValidator, ...] = ()
    requires_nlgeom: bool = False

    @property
    def solver_token(self) -> str:
        """Return the suanPan material model token for this law."""
        realization = self.realizations.get("3d") or next(iter(self.realizations.values()))
        return realization.model_command.tokens[-1]

    @property
    def wrapper_parameters(self) -> tuple[str, ...]:
        """Return parameters that select a realization wrapper rather than material data."""
        names = {
            realization.wrapper_parameter
            for realization in self.realizations.values()
            if realization.wrapper_parameter is not None
        }
        return tuple(sorted(names))

    @property
    def user_parameters(self) -> tuple[FieldDefinition, ...]:
        """Return the user-facing parameter declarations in catalog order."""
        wrappers = set(self.wrapper_parameters)
        return tuple(item for item in self.parameters if item.key not in wrappers)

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
        for rule in self.validation_rules:
            problems.extend(rule(parameters))
        return tuple(problems)


def _plane_type_parameter() -> FieldDefinition:
    return FieldDefinition(
        "plane_type",
        ValueType.INTEGER,
        required=False,
        default=0,
        choices=(0, 1),
        doc="0 selects the plane-stress wrapper, 1 selects the plane-strain wrapper "
        "for 2D formulations",
    )


def _wrapped_realization(command: CommandDefinition) -> MaterialRealization:
    return MaterialRealization(
        model_command=command,
        wrapper_parameter="plane_type",
        wrapper_commands={
            0: MATERIAL_PLANE_STRESS,
            1: MATERIAL_PLANE_STRAIN,
        },
    )


def _law_parameters(command: CommandDefinition) -> tuple[FieldDefinition, ...]:
    return (*command.fields[1:], _plane_type_parameter())


def _yeoh_lengths(parameters: Mapping[str, object]) -> tuple[str, ...]:
    a0 = parameters.get("a0")
    a1 = parameters.get("a1")
    if not isinstance(a0, tuple | list) or not isinstance(a1, tuple | list):
        return ()
    if not a0 or not a1:
        return ()
    if len(a0) != len(a1):
        return (
            f"field 'a0' has {len(a0)} constants but 'a1' has {len(a1)}; Yeoh requires "
            "equal-length constant lists",
        )
    return ()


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
    supported_responses=("linear_elastic", CONTINUUM_MECHANICS),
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

BILINEAR_J2 = MaterialLawDefinition(
    key="bilinear_j2",
    parameters=_law_parameters(MATERIAL_BILINEAR_J2),
    supported_responses=("elastoplastic", CONTINUUM_MECHANICS),
    realizations={
        "2d": _wrapped_realization(MATERIAL_BILINEAR_J2),
        "3d": MaterialRealization(model_command=MATERIAL_BILINEAR_J2),
    },
    description="Bilinear J2 elastoplastic material with mixed isotropic/kinematic hardening",
)

BLATZ_KO = MaterialLawDefinition(
    key="blatz_ko",
    parameters=_law_parameters(MATERIAL_BLATZKO),
    supported_responses=("nonlinear_elastic", CONTINUUM_MECHANICS),
    realizations={
        "2d": _wrapped_realization(MATERIAL_BLATZKO),
        "3d": MaterialRealization(model_command=MATERIAL_BLATZKO),
    },
    description="Blatz-Ko compressible hyperelastic material",
    requires_nlgeom=True,
)

MOONEY_RIVLIN = MaterialLawDefinition(
    key="mooney_rivlin",
    parameters=_law_parameters(MATERIAL_MOONEY_RIVLIN),
    supported_responses=("nonlinear_elastic", CONTINUUM_MECHANICS),
    realizations={
        "2d": _wrapped_realization(MATERIAL_MOONEY_RIVLIN),
        "3d": MaterialRealization(model_command=MATERIAL_MOONEY_RIVLIN),
    },
    description="Mooney-Rivlin hyperelastic material with volumetric penalty stiffness",
    requires_nlgeom=True,
)

CDP = MaterialLawDefinition(
    key="cdp",
    parameters=_law_parameters(MATERIAL_CDP),
    supported_responses=("plastic_damage", CONTINUUM_MECHANICS),
    realizations={
        "2d": _wrapped_realization(MATERIAL_CDP),
        "3d": MaterialRealization(model_command=MATERIAL_CDP),
    },
    description="Concrete damaged plasticity material with tensile and compressive damage",
)

YEOH = MaterialLawDefinition(
    key="yeoh",
    parameters=_law_parameters(MATERIAL_YEOH),
    supported_responses=("nonlinear_elastic", CONTINUUM_MECHANICS),
    realizations={
        "2d": _wrapped_realization(MATERIAL_YEOH),
        "3d": MaterialRealization(model_command=MATERIAL_YEOH),
    },
    description="Yeoh hyperelastic material with arbitrary-order deviatoric and volumetric terms",
    validation_rules=(_yeoh_lengths,),
    requires_nlgeom=True,
)

MATERIALS: dict[str, MaterialLawDefinition] = {
    law.key: law for law in (ELASTIC, BILINEAR_J2, BLATZ_KO, CDP, MOONEY_RIVLIN, YEOH)
}
