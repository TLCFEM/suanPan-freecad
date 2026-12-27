"""Element-formulation declarations."""

from __future__ import annotations

from dataclasses import dataclass

from ..framework.fields import REQUIRED, CommandDefinition, FieldDefinition, ValueType
from ..framework.units import LENGTH, Quantity

__all__ = [
    "C3D4",
    "C3D8",
    "C3D20",
    "CP3",
    "CP4",
    "CP6",
    "CP8",
    "DKTS3",
    "FORMULATIONS",
    "S4",
    "SGCMS",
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


def _thickness_field(*, required: bool = False) -> FieldDefinition:
    return FieldDefinition(
        "thickness",
        ValueType.QUANTITY,
        LENGTH,
        required=required,
        default=REQUIRED if required else Quantity(1.0, LENGTH),
    )


def _flag_field(key: str, default: bool) -> FieldDefinition:
    return FieldDefinition(key, ValueType.FLAG, required=False, default=default)


def _element_command(
    key: str,
    token: str,
    *,
    thickness: bool = False,
    thickness_required: bool = False,
    reduced_scheme: bool = False,
    reduced_default: bool = False,
    penalty: bool = False,
    num_ip: bool = False,
) -> CommandDefinition:
    fields = [
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("nodes", ValueType.NODE_SELECTION),
        FieldDefinition("material", ValueType.INTEGER),
    ]
    if thickness:
        fields.append(_thickness_field(required=thickness_required))
    if reduced_scheme:
        fields.append(_flag_field("reduced_scheme", reduced_default))
    if num_ip:
        fields.append(FieldDefinition("num_ip", ValueType.INTEGER, required=False, default=3))
    fields.append(_flag_field("nlgeom", False))
    if penalty:
        fields.append(FieldDefinition("penalty", ValueType.REAL, required=False, default=1.0))
    return CommandDefinition(
        key=key,
        tokens=("element", token),
        tag_namespace="element",
        fields=tuple(fields),
    )


def _c3d8_command() -> CommandDefinition:
    return CommandDefinition(
        key="element.c3d8",
        tokens=("element", "C3D8"),
        tag_namespace="element",
        fields=(
            FieldDefinition("tag", ValueType.INTEGER),
            FieldDefinition("nodes", ValueType.NODE_SELECTION),
            FieldDefinition("material", ValueType.INTEGER),
            FieldDefinition(
                "reduced_scheme",
                ValueType.CHOICE,
                required=False,
                default="I",
                choices=("I", "R"),
            ),
            _flag_field("nlgeom", False),
            FieldDefinition("penalty", ValueType.REAL, required=False, default=1.0),
        ),
    )


def _membrane(key: str, topology_key: str, command: CommandDefinition) -> FormulationDefinition:
    return FormulationDefinition(
        key=key,
        command=command,
        traits=FormulationTraits(
            topology_key=topology_key,
            kinematic_family="membrane",
            analysis_dimension=2,
            material_dimension=2,
            nodal_dofs=("UX", "UY"),
            constitutive_requirements=("linear_elastic",),
            section_requirements=("thickness",),
            output_capabilities=("U", "S"),
        ),
    )


def _shell(key: str, topology_key: str, command: CommandDefinition) -> FormulationDefinition:
    return FormulationDefinition(
        key=key,
        command=command,
        traits=FormulationTraits(
            topology_key=topology_key,
            kinematic_family="shell",
            analysis_dimension=3,
            material_dimension=2,
            nodal_dofs=("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ"),
            constitutive_requirements=("linear_elastic",),
            section_requirements=("thickness",),
            output_capabilities=("U", "S", "E"),
            supports_pressure=True,
        ),
    )


def _solid(
    key: str, topology_key: str, command: CommandDefinition, outputs: tuple[str, ...]
) -> FormulationDefinition:
    return FormulationDefinition(
        key=key,
        command=command,
        traits=FormulationTraits(
            topology_key=topology_key,
            kinematic_family="solid",
            analysis_dimension=3,
            material_dimension=3,
            nodal_dofs=("UX", "UY", "UZ"),
            constitutive_requirements=("linear_elastic",),
            section_requirements=(),
            output_capabilities=outputs,
            supports_pressure=True,
        ),
    )


CP3 = _membrane(
    "membrane.cp3",
    "tria3",
    _element_command("element.cp3", "CP3", thickness=True),
)

CP4 = _membrane(
    "membrane.cp4",
    "quad4",
    _element_command("element.cp4", "CP4", thickness=True, reduced_scheme=True, penalty=True),
)

CP6 = FormulationDefinition(
    key="membrane.cp6",
    command=_element_command("element.cp6", "CP6", thickness=True),
    traits=FormulationTraits(
        topology_key="tria6",
        kinematic_family="membrane",
        analysis_dimension=2,
        material_dimension=2,
        nodal_dofs=("UX", "UY"),
        constitutive_requirements=("linear_elastic",),
        section_requirements=("thickness",),
        output_capabilities=("U", "S", "E"),
    ),
)

CP8 = FormulationDefinition(
    key="membrane.cp8",
    command=_element_command("element.cp8", "CP8", thickness=True, reduced_scheme=True),
    traits=FormulationTraits(
        topology_key="quad8",
        kinematic_family="membrane",
        analysis_dimension=2,
        material_dimension=2,
        nodal_dofs=("UX", "UY"),
        constitutive_requirements=("linear_elastic",),
        section_requirements=("thickness",),
        output_capabilities=("U", "S", "E"),
    ),
)

DKTS3 = _shell(
    "shell.dkts3",
    "tria3",
    _element_command(
        "element.dkts3",
        "DKTS3",
        thickness=True,
        thickness_required=True,
        num_ip=True,
    ),
)

S4 = _shell(
    "shell.s4",
    "quad4",
    _element_command("element.s4", "S4", thickness=True),
)

SGCMS = _shell(
    "shell.sgcms",
    "quad4",
    _element_command("element.sgcms", "SGCMS", thickness=True),
)

C3D4 = _solid(
    "solid.c3d4",
    "tetra4",
    _element_command("element.c3d4", "C3D4"),
    ("U", "S", "E"),
)

C3D8 = _solid(
    "solid.c3d8",
    "hexa8",
    _c3d8_command(),
    ("U", "S", "E"),
)

C3D20 = _solid(
    "solid.c3d20",
    "hexa20",
    _element_command(
        "element.c3d20",
        "C3D20",
        reduced_scheme=True,
        reduced_default=True,
    ),
    ("U", "S", "E"),
)

FORMULATIONS: dict[str, FormulationDefinition] = {
    definition.key: definition
    for definition in (CP3, CP4, CP6, CP8, DKTS3, S4, SGCMS, C3D4, C3D8, C3D20)
}


def default_formulation(
    topology_key: str,
    section_key: str | None,
    analysis_dimension: int,
) -> str | None:
    """Return the declared default formulation for a topology, section, and dimension."""
    if analysis_dimension == 2:
        return {
            "tria3": CP3.key,
            "tria6": CP6.key,
            "quad4": CP4.key,
            "quad8": CP8.key,
        }.get(topology_key)
    if analysis_dimension == 3:
        if topology_key == "tetra4":
            return C3D4.key
        if topology_key == "hexa8":
            return C3D8.key
        if topology_key == "hexa20":
            return C3D20.key
        if section_key == "shell_thickness":
            if topology_key == "tria3":
                return DKTS3.key
            if topology_key == "quad4":
                return S4.key
        return None
    return None
