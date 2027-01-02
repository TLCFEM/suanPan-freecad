"""Element-formulation declarations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..framework.fields import REQUIRED, CommandDefinition, FieldDefinition, ValueType
from ..framework.units import AREA, LENGTH, Quantity
from .materials import CONTINUUM_MECHANICS
from .outputs import DYNAMIC_OUTPUTS, MATERIAL_OUTPUTS

__all__ = [
    "ALLMAN",
    "B21",
    "B31",
    "C3D4",
    "C3D8",
    "C3D20",
    "CP3",
    "CP4",
    "CP6",
    "CP8",
    "DKTS3",
    "FORMULATIONS",
    "GCMQ",
    "GQ12",
    "PS",
    "QE2",
    "S4",
    "SGCMQ",
    "SGCMS",
    "T2D2",
    "T3D2",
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
    supports_nlgeom: bool = True
    stress_frame: str = "global"
    recovery_key: str | None = None
    requires_section: bool = False
    section_families: tuple[str, ...] = ()

    @property
    def has_rotations(self) -> bool:
        """Return whether the formulation carries rotational degrees of freedom."""
        return any(dof.startswith("ROT") for dof in self.nodal_dofs)


_OPTION_EXCLUDED_FIELDS = frozenset(
    {
        "tag",
        "nodes",
        "material",
        "section",
        "orientation",
        "thickness",
        "nlgeom",
        "nonlinear",
    }
)


@dataclass(frozen=True, slots=True)
class FormulationDefinition:
    """A solver element command plus its topology and mechanical traits."""

    key: str
    command: CommandDefinition
    traits: FormulationTraits
    description: str = ""
    selector_field: FieldDefinition | None = None
    command_variants: Mapping[str, CommandDefinition] = field(default_factory=dict)

    @property
    def solver_token(self) -> str:
        """Return the suanPan element type token."""
        return self.command.tokens[-1]

    @property
    def option_fields(self) -> tuple[FieldDefinition, ...]:
        """Return optional element parameters that users may override by name.

        Structural fields, section-supplied thickness, and the analysis-wide nonlinear switch
        are not per-formulation element options. A token-selecting field, when declared, is an
        option even though it is encoded in the element type token rather than as an argument.
        """
        selector = (self.selector_field,) if self.selector_field is not None else ()
        return selector + tuple(
            declaration
            for declaration in self.command.fields
            if not declaration.required and declaration.key not in _OPTION_EXCLUDED_FIELDS
        )

    def command_for(self, selector: object) -> CommandDefinition | None:
        """Return the command variant selected by *selector*, or ``None`` if unknown."""
        if self.selector_field is None:
            return self.command
        if not isinstance(selector, str):
            return None
        return self.command_variants.get(selector)

    def command_for_parameters(self, parameters: Mapping[str, object]) -> CommandDefinition | None:
        """Return the command selected by an element-parameter mapping."""
        if self.selector_field is None:
            return self.command
        selector = parameters.get(self.selector_field.key, self.selector_field.default)
        return self.command_for(selector)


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
    nlgeom: bool = True,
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
    if nlgeom:
        fields.append(_flag_field("nlgeom", False))
    if penalty:
        fields.append(FieldDefinition("penalty", ValueType.REAL, required=False, default=1.0))
    return CommandDefinition(
        key=key,
        tokens=("element", token),
        tag_namespace="element",
        fields=tuple(fields),
    )


def _membrane_element_command(
    key: str,
    token: str,
    *extra: FieldDefinition,
    nlgeom: bool = False,
) -> CommandDefinition:
    """Build a membrane command whose optional parameters follow the thickness."""
    fields = [
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("nodes", ValueType.NODE_SELECTION),
        FieldDefinition("material", ValueType.INTEGER),
        _thickness_field(),
        *extra,
    ]
    if nlgeom:
        fields.append(_flag_field("nlgeom", False))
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
                default="G",
                choices=("G", "I", "R"),
            ),
            _flag_field("nlgeom", False),
            FieldDefinition("penalty", ValueType.REAL, required=False, default=1.0),
        ),
    )


def _membrane(
    key: str,
    topology_key: str,
    command: CommandDefinition,
    *,
    description: str = "",
    outputs: tuple[str, ...] = ("U", "S"),
    supports_nlgeom: bool = True,
) -> FormulationDefinition:
    return FormulationDefinition(
        key=key,
        command=command,
        description=description,
        traits=FormulationTraits(
            topology_key=topology_key,
            kinematic_family="membrane",
            analysis_dimension=2,
            material_dimension=2,
            nodal_dofs=("UX", "UY"),
            constitutive_requirements=(CONTINUUM_MECHANICS,),
            section_requirements=("thickness",),
            output_capabilities=(*outputs, *DYNAMIC_OUTPUTS, *MATERIAL_OUTPUTS),
            supports_nlgeom=supports_nlgeom,
            requires_section=True,
            section_families=("shell_thickness",),
        ),
    )


def _drilling_membrane(
    key: str,
    topology_key: str,
    command: CommandDefinition,
    *,
    description: str = "",
    selector_field: FieldDefinition | None = None,
    command_variants: Mapping[str, CommandDefinition] | None = None,
) -> FormulationDefinition:
    return FormulationDefinition(
        key=key,
        command=command,
        description=description,
        selector_field=selector_field,
        command_variants=command_variants or {},
        traits=FormulationTraits(
            topology_key=topology_key,
            kinematic_family="membrane",
            analysis_dimension=2,
            material_dimension=2,
            nodal_dofs=("UX", "UY", "ROTZ"),
            constitutive_requirements=(CONTINUUM_MECHANICS,),
            section_requirements=("thickness",),
            output_capabilities=("U", "S", "E", *DYNAMIC_OUTPUTS, *MATERIAL_OUTPUTS),
            supports_nlgeom=False,
            requires_section=True,
            section_families=("shell_thickness",),
        ),
    )


def _shell(
    key: str,
    topology_key: str,
    command: CommandDefinition,
    *,
    description: str = "",
) -> FormulationDefinition:
    return FormulationDefinition(
        key=key,
        command=command,
        description=description,
        traits=FormulationTraits(
            topology_key=topology_key,
            kinematic_family="shell",
            analysis_dimension=3,
            material_dimension=2,
            nodal_dofs=("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ"),
            constitutive_requirements=(CONTINUUM_MECHANICS,),
            section_requirements=("thickness",),
            output_capabilities=("U", "S", "E", *DYNAMIC_OUTPUTS),
            supports_pressure=True,
            requires_section=True,
            section_families=("shell_thickness",),
        ),
    )


def _solid(
    key: str,
    topology_key: str,
    command: CommandDefinition,
    outputs: tuple[str, ...],
    *,
    description: str = "",
) -> FormulationDefinition:
    return FormulationDefinition(
        key=key,
        command=command,
        description=description,
        traits=FormulationTraits(
            topology_key=topology_key,
            kinematic_family="solid",
            analysis_dimension=3,
            material_dimension=3,
            nodal_dofs=("UX", "UY", "UZ"),
            constitutive_requirements=(CONTINUUM_MECHANICS,),
            section_requirements=(),
            output_capabilities=(*outputs, *DYNAMIC_OUTPUTS, *MATERIAL_OUTPUTS),
            supports_pressure=True,
        ),
    )


def _area_field() -> FieldDefinition:
    return FieldDefinition("area", ValueType.QUANTITY, AREA)


def _line_element_command(
    key: str,
    token: str,
    fields: tuple[FieldDefinition, ...],
) -> CommandDefinition:
    return CommandDefinition(
        key=key,
        tokens=("element", token),
        tag_namespace="element",
        fields=(
            FieldDefinition("tag", ValueType.INTEGER),
            FieldDefinition("nodes", ValueType.NODE_SELECTION),
            *fields,
        ),
    )


def _truss_command(key: str, token: str, *, rigidity: bool) -> CommandDefinition:
    fields = [
        FieldDefinition("material", ValueType.INTEGER),
        _area_field(),
        _flag_field("nonlinear", False),
        _flag_field("update_area", False),
        _flag_field("log_strain", False),
    ]
    if rigidity:
        fields.append(FieldDefinition("rigidity", ValueType.REAL, required=False, default=-1.0))
    return _line_element_command(key, token, tuple(fields))


def _beam_command(key: str, token: str, *, orientation: bool) -> CommandDefinition:
    fields = [
        FieldDefinition("section", ValueType.INTEGER),
    ]
    if orientation:
        fields.append(FieldDefinition("orientation", ValueType.INTEGER))
    fields.append(FieldDefinition("int_pt", ValueType.INTEGER, required=False, default=6))
    fields.append(_flag_field("nlgeom", False))
    return _line_element_command(key, token, tuple(fields))


def _truss(
    key: str,
    command: CommandDefinition,
    *,
    dimension: int,
    description: str = "",
) -> FormulationDefinition:
    dofs = ("UX", "UY") if dimension == 2 else ("UX", "UY", "UZ")
    return FormulationDefinition(
        key=key,
        command=command,
        description=description,
        traits=FormulationTraits(
            topology_key="line2",
            kinematic_family="truss",
            analysis_dimension=dimension,
            material_dimension=1,
            nodal_dofs=dofs,
            constitutive_requirements=(CONTINUUM_MECHANICS,),
            section_requirements=("area",),
            output_capabilities=("U", "S", "E", *DYNAMIC_OUTPUTS),
            requires_section=True,
            section_families=("truss_area",),
        ),
    )


def _beam(
    key: str,
    command: CommandDefinition,
    *,
    dimension: int,
    sections: tuple[str, ...],
    description: str = "",
) -> FormulationDefinition:
    dofs = ("UX", "UY", "ROTZ") if dimension == 2 else ("UX", "UY", "UZ", "ROTX", "ROTY", "ROTZ")
    return FormulationDefinition(
        key=key,
        command=command,
        description=description,
        traits=FormulationTraits(
            topology_key="line2",
            kinematic_family="beam",
            analysis_dimension=dimension,
            material_dimension=1,
            nodal_dofs=dofs,
            constitutive_requirements=(CONTINUUM_MECHANICS,),
            section_requirements=(),
            output_capabilities=("U", "S", "E", *DYNAMIC_OUTPUTS),
            requires_section=True,
            section_families=sections,
        ),
    )


T2D2 = _truss(
    "truss.t2d2",
    _truss_command("element.t2d2", "T2D2", rigidity=True),
    dimension=2,
    description="2-node planar truss element",
)

T3D2 = _truss(
    "truss.t3d2",
    _truss_command("element.t3d2", "T3D2", rigidity=False),
    dimension=3,
    description="2-node spatial truss element",
)

B21 = _beam(
    "beam.b21",
    _beam_command("element.b21", "B21", orientation=False),
    dimension=2,
    sections=("rectangle_2d", "circle_2d"),
    description="2-node planar beam element",
)

B31 = _beam(
    "beam.b31",
    _beam_command("element.b31", "B31", orientation=True),
    dimension=3,
    sections=("rectangle_3d", "circle_3d"),
    description="2-node spatial beam element",
)

CP3 = _membrane(
    "membrane.cp3",
    "tria3",
    _element_command("element.cp3", "CP3", thickness=True),
    description="3-node linear triangular membrane element",
    outputs=("U", "S", "E"),
)

CP4 = _membrane(
    "membrane.cp4",
    "quad4",
    _element_command("element.cp4", "CP4", thickness=True, reduced_scheme=True, penalty=True),
    description="4-node bilinear quadrilateral membrane element",
    outputs=("U", "S", "E"),
)

ALLMAN = _drilling_membrane(
    "membrane.allman",
    "tria3",
    _membrane_element_command("element.allman", "Allman"),
    description="3-node triangular membrane with drilling rotation (Allman)",
)

GCMQ = _drilling_membrane(
    "membrane.gcmq",
    "quad4",
    _membrane_element_command(
        "element.gcmq",
        "GCMQ",
        FieldDefinition(
            "int_scheme",
            ValueType.CHOICE,
            required=False,
            default="G",
            choices=("I", "G", "L"),
        ),
    ),
    description="4-node quadrilateral membrane with drilling rotation (GCMQ)",
)


def _sgcmq_command(scheme: str) -> CommandDefinition:
    return _membrane_element_command(
        f"element.sgcmq.{scheme.lower()}",
        f"SGCMQ{scheme}",
        FieldDefinition(
            "objective_length",
            ValueType.REAL,
            required=False,
            default=-1.0,
        ),
    )


_SGCMQ_SCHEMES = ("I", "G", "L")

SGCMQ = _drilling_membrane(
    "membrane.sgcmq",
    "quad4",
    _sgcmq_command("I"),
    description="4-node quadrilateral membrane with drilling rotation (SGCMQ)",
    selector_field=FieldDefinition(
        "int_scheme",
        ValueType.CHOICE,
        required=False,
        default="I",
        choices=_SGCMQ_SCHEMES,
    ),
    command_variants={scheme: _sgcmq_command(scheme) for scheme in _SGCMQ_SCHEMES},
)

GQ12 = _drilling_membrane(
    "membrane.gq12",
    "quad4",
    _membrane_element_command("element.gq12", "GQ12"),
    description="4-node quadrilateral membrane with drilling rotation (GQ12)",
)

PS = _membrane(
    "membrane.ps",
    "quad4",
    _membrane_element_command("element.ps", "PS"),
    description="4-node quadrilateral membrane element (PS, linear only)",
    outputs=("U", "S", "E"),
    supports_nlgeom=False,
)

QE2 = _membrane(
    "membrane.qe2",
    "quad4",
    _membrane_element_command("element.qe2", "QE2"),
    description="4-node quadrilateral membrane element (QE2, linear only)",
    outputs=("U", "S", "E"),
    supports_nlgeom=False,
)

CP6 = FormulationDefinition(
    key="membrane.cp6",
    command=_element_command("element.cp6", "CP6", thickness=True),
    description="6-node quadratic triangular membrane element",
    traits=FormulationTraits(
        topology_key="tria6",
        kinematic_family="membrane",
        analysis_dimension=2,
        material_dimension=2,
        nodal_dofs=("UX", "UY"),
        constitutive_requirements=(CONTINUUM_MECHANICS,),
        section_requirements=("thickness",),
        output_capabilities=("U", "S", "E", *DYNAMIC_OUTPUTS, *MATERIAL_OUTPUTS),
    ),
)

CP8 = FormulationDefinition(
    key="membrane.cp8",
    command=_element_command("element.cp8", "CP8", thickness=True, reduced_scheme=True),
    description="8-node quadratic quadrilateral membrane element",
    traits=FormulationTraits(
        topology_key="quad8",
        kinematic_family="membrane",
        analysis_dimension=2,
        material_dimension=2,
        nodal_dofs=("UX", "UY"),
        constitutive_requirements=(CONTINUUM_MECHANICS,),
        section_requirements=("thickness",),
        output_capabilities=("U", "S", "E", *DYNAMIC_OUTPUTS, *MATERIAL_OUTPUTS),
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
    description="3-node discrete Kirchhoff triangular shell element",
)

S4 = _shell(
    "shell.s4",
    "quad4",
    _element_command("element.s4", "S4", thickness=True),
    description="4-node shell element",
)

SGCMS = _shell(
    "shell.sgcms",
    "quad4",
    _element_command("element.sgcms", "SGCMS", thickness=True),
    description="4-node shell element with drilling rotation",
)

C3D4 = _solid(
    "solid.c3d4",
    "tetra4",
    _element_command("element.c3d4", "C3D4"),
    ("U", "S", "E"),
    description="4-node linear tetrahedral solid element",
)

C3D8 = _solid(
    "solid.c3d8",
    "hexa8",
    _c3d8_command(),
    ("U", "S", "E"),
    description="8-node linear hexahedral solid element",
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
    description="20-node quadratic hexahedral solid element",
)

FORMULATIONS: dict[str, FormulationDefinition] = {
    definition.key: definition
    for definition in (
        CP3,
        CP4,
        CP6,
        CP8,
        ALLMAN,
        GCMQ,
        SGCMQ,
        GQ12,
        PS,
        QE2,
        DKTS3,
        S4,
        SGCMS,
        C3D4,
        C3D8,
        C3D20,
        T2D2,
        T3D2,
        B21,
        B31,
    )
}


def default_formulation(
    topology_key: str,
    section_key: str | None,
    analysis_dimension: int,
) -> str | None:
    """Return the declared default formulation for a topology, section, and dimension."""
    if topology_key == "line2":
        if section_key == "truss_area":
            return T2D2.key if analysis_dimension == 2 else T3D2.key
        if analysis_dimension == 2 and section_key in {"rectangle_2d", "circle_2d"}:
            return B21.key
        if analysis_dimension == 3 and section_key in {"rectangle_3d", "circle_3d"}:
            return B31.key
        return None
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
