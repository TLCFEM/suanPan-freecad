"""Element-formulation declarations."""

from __future__ import annotations

from dataclasses import dataclass

from ..framework.fields import CommandDefinition, FieldDefinition, ValueType
from ..framework.units import LENGTH

__all__ = [
    "C3D4",
    "C3D8",
    "CP3",
    "CP4",
    "FORMULATIONS",
    "S4",
    "FormulationDefinition",
    "FormulationTraits",
    "default_formulation",
]


@dataclass(frozen=True, slots=True)
class FormulationTraits:
    """Mechanical traits used by resolution and output compatibility checks."""

    topology_key: str
    kinematic_family: str
    analysis_dimension: int
    material_dimension: int
    nodal_dofs: tuple[str, ...]
    constitutive_requirements: tuple[str, ...]
    section_requirements: tuple[str, ...]
    output_capabilities: tuple[str, ...]
    supports_pressure: bool = False
    stress_frame: str = "global"
    recovery_key: str | None = None

    @property
    def has_rotations(self) -> bool:
        """Return whether the formulation carries rotational degrees of freedom."""
        return any(dof.startswith("ROT") for dof in self.nodal_dofs)


@dataclass(frozen=True, slots=True)
class FormulationDefinition:
    """A solver element command plus its topology and mechanical traits."""

    key: str
    command: CommandDefinition
    traits: FormulationTraits


def _element_command(
    key: str,
    token: str,
    *,
    thickness: bool = False,
) -> CommandDefinition:
    fields = [
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("nodes", ValueType.NODE_SELECTION),
        FieldDefinition("material", ValueType.INTEGER),
    ]
    if thickness:
        fields.append(
            FieldDefinition(
                "thickness",
                ValueType.QUANTITY,
                LENGTH,
                required=False,
                default=None,
            )
        )
    return CommandDefinition(
        key=key,
        tokens=("element", token),
        tag_namespace="element",
        fields=tuple(fields),
    )


CP3 = FormulationDefinition(
    key="membrane.cp3",
    command=_element_command("element.cp3", "CP3", thickness=True),
    traits=FormulationTraits(
        topology_key="tria3",
        kinematic_family="membrane",
        analysis_dimension=2,
        material_dimension=2,
        nodal_dofs=("UX", "UY"),
        constitutive_requirements=("linear_elastic",),
        section_requirements=("thickness",),
        output_capabilities=("U", "S"),
        supports_pressure=True,
    ),
)

CP4 = FormulationDefinition(
    key="membrane.cp4",
    command=_element_command("element.cp4", "CP4", thickness=True),
    traits=FormulationTraits(
        topology_key="quad4",
        kinematic_family="membrane",
        analysis_dimension=2,
        material_dimension=2,
        nodal_dofs=("UX", "UY"),
        constitutive_requirements=("linear_elastic",),
        section_requirements=("thickness",),
        output_capabilities=("U", "S"),
        supports_pressure=True,
    ),
)

S4 = FormulationDefinition(
    key="shell.s4",
    command=_element_command("element.s4", "S4", thickness=True),
    traits=FormulationTraits(
        topology_key="quad4",
        kinematic_family="shell",
        analysis_dimension=3,
        material_dimension=2,
        nodal_dofs=("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ"),
        constitutive_requirements=("linear_elastic",),
        section_requirements=("thickness",),
        output_capabilities=("U",),
        supports_pressure=True,
    ),
)

C3D4 = FormulationDefinition(
    key="solid.c3d4",
    command=_element_command("element.c3d4", "C3D4"),
    traits=FormulationTraits(
        topology_key="tetra4",
        kinematic_family="solid",
        analysis_dimension=3,
        material_dimension=3,
        nodal_dofs=("UX", "UY", "UZ"),
        constitutive_requirements=("linear_elastic",),
        section_requirements=(),
        output_capabilities=("U", "S", "E"),
        supports_pressure=True,
    ),
)

C3D8 = FormulationDefinition(
    key="solid.c3d8",
    command=_element_command("element.c3d8", "C3D8"),
    traits=FormulationTraits(
        topology_key="hexa8",
        kinematic_family="solid",
        analysis_dimension=3,
        material_dimension=3,
        nodal_dofs=("UX", "UY", "UZ"),
        constitutive_requirements=("linear_elastic",),
        section_requirements=(),
        output_capabilities=("U", "S", "E"),
        supports_pressure=True,
    ),
)

FORMULATIONS: dict[str, FormulationDefinition] = {
    definition.key: definition for definition in (CP3, CP4, S4, C3D4, C3D8)
}


def default_formulation(
    topology_key: str,
    section_key: str | None,
    analysis_dimension: int,
) -> str | None:
    """Return the declared default formulation for a topology, section, and dimension."""
    if analysis_dimension == 2:
        if topology_key == "tria3":
            return CP3.key
        if topology_key == "quad4":
            return CP4.key
        return None
    if analysis_dimension == 3:
        if topology_key == "tetra4":
            return C3D4.key
        if topology_key == "hexa8":
            return C3D8.key
        if topology_key == "quad4" and section_key == "shell_thickness":
            return S4.key
        return None
    return None
