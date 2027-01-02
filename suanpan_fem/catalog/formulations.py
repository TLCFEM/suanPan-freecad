"""Element-formulation declarations."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from ..framework.fields import REQUIRED, CommandDefinition, FieldDefinition, ValueType
from ..framework.units import AREA, LENGTH, Quantity
from .commands import integration_points
from .materials import CONTINUUM_MECHANICS
from .outputs import DYNAMIC_OUTPUTS, MATERIAL_OUTPUTS, OutputDefinition, local_outputs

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
    output_overrides: Mapping[str, OutputDefinition] = field(default_factory=dict)
    selector_fields: tuple[FieldDefinition, ...] = ()
    selector_defaults: Mapping[str, Mapping[object, object]] = field(default_factory=dict)
    command_variants: Mapping[object, CommandDefinition] = field(default_factory=dict)
    parameter_variants: Mapping[str, Mapping[object, CommandDefinition]] = field(
        default_factory=dict
    )

    @property
    def selector_field(self) -> FieldDefinition | None:
        """Return the primary selector field when one is declared."""
        return self.selector_fields[0] if self.selector_fields else None

    @property
    def variant_fields(self) -> tuple[FieldDefinition, ...]:
        """Return the option fields whose values select a command variant."""
        return self.selector_fields

    @property
    def solver_token(self) -> str:
        """Return the suanPan element type token."""
        return self.command.tokens[-1]

    @property
    def option_fields(self) -> tuple[FieldDefinition, ...]:
        """Return optional element parameters that users may override by name.

        Structural fields, section-supplied thickness, and the analysis-wide nonlinear switch
        are not per-formulation element options. Token-selecting fields, when declared, are
        options even though they are encoded in the element type token rather than as arguments.
        """
        fields = list(self.variant_fields)
        seen = {declaration.key for declaration in fields}
        commands = (
            self.command,
            *self.command_variants.values(),
            *(
                variant
                for variants in self.parameter_variants.values()
                for variant in variants.values()
            ),
        )
        for command in commands:
            for declaration in command.fields:
                if (
                    declaration.required
                    or declaration.key in _OPTION_EXCLUDED_FIELDS
                    or declaration.key in seen
                ):
                    continue
                fields.append(declaration)
                seen.add(declaration.key)
        return tuple(fields)

    def _variant_key(self, values: tuple[object, ...]) -> object:
        return values[0] if len(values) == 1 else values

    def selector_values(self, parameters: Mapping[str, object]) -> tuple[object, ...]:
        """Return selector field values with catalog defaults applied."""
        values: list[object] = []
        for declaration in self.variant_fields:
            if declaration.key in parameters:
                value = parameters[declaration.key]
            else:
                value = declaration.default
                overrides = self.selector_defaults.get(declaration.key, {})
                if values and overrides:
                    condition = self._variant_key(tuple(values))
                    if condition in overrides:
                        value = overrides[condition]
            values.append(value)
        return tuple(values)

    def command_for(self, selector: object) -> CommandDefinition | None:
        """Return the command variant selected by *selector*, or ``None`` if unknown."""
        fields = self.variant_fields
        if not fields:
            return self.command
        if len(fields) == 1:
            return self.command_variants.get(selector)
        if not isinstance(selector, tuple) or len(selector) != len(fields):
            return None
        return self.command_variants.get(selector)

    def command_for_parameters(self, parameters: Mapping[str, object]) -> CommandDefinition | None:
        """Return the command selected by an element-parameter mapping."""
        fields = self.variant_fields
        if not fields:
            return self.command
        key = self._variant_key(self.selector_values(parameters))
        for name, variants in self.parameter_variants.items():
            if name in parameters:
                command = variants.get(key)
                if command is not None:
                    return command
        return self.command_variants.get(key)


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
        fields.append(integration_points("num_ip", 3, 2))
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
    selector_fields: tuple[FieldDefinition, ...] = (),
    selector_defaults: Mapping[str, Mapping[object, object]] | None = None,
    command_variants: Mapping[object, CommandDefinition] | None = None,
    parameter_variants: Mapping[str, Mapping[object, CommandDefinition]] | None = None,
) -> FormulationDefinition:
    return FormulationDefinition(
        key=key,
        command=command,
        description=description,
        selector_fields=selector_fields,
        selector_defaults=selector_defaults or {},
        command_variants=command_variants or {},
        parameter_variants=parameter_variants or {},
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
        output_overrides=local_outputs("shell", 3),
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
    fields.append(integration_points("int_pt", 6, 3))
    fields.append(_flag_field("nonlinear", False))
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
        output_overrides=local_outputs("truss", dimension),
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
        output_overrides=local_outputs("beam", dimension),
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

_GCMQ_SCHEMES = ("I", "G", "L")


def _objective_length_field() -> FieldDefinition:
    return FieldDefinition(
        "objective_length",
        ValueType.REAL,
        required=False,
        default=-1.0,
    )


def _sgcmq_command(scheme: str) -> CommandDefinition:
    return _membrane_element_command(
        f"element.sgcmq.{scheme.lower()}",
        f"SGCMQ{scheme}",
        _objective_length_field(),
    )


_GCMQ_PLAIN = _membrane_element_command(
    "element.gcmq",
    "GCMQ",
    FieldDefinition(
        "int_scheme",
        ValueType.CHOICE,
        required=False,
        default="G",
        choices=_GCMQ_SCHEMES,
    ),
)


def _gcmq_command(scheme: str) -> CommandDefinition:
    return _membrane_element_command(
        f"element.gcmq.{scheme.lower()}",
        f"GCMQ{scheme}",
        _objective_length_field(),
    )


_GCMQ_VARIANTS = {
    **{(False, scheme): _GCMQ_PLAIN for scheme in _GCMQ_SCHEMES},
    **{(True, scheme): _sgcmq_command(scheme) for scheme in _GCMQ_SCHEMES},
}

_GCMQ_OBJECTIVE_LENGTH_VARIANTS = {
    (False, scheme): _gcmq_command(scheme) for scheme in _GCMQ_SCHEMES
}

GCMQ = _drilling_membrane(
    "membrane.gcmq",
    "quad4",
    _GCMQ_PLAIN,
    description=(
        "4-node quadrilateral membrane with drilling rotation (GCMQ; enable simplified for SGCMQ)"
    ),
    selector_fields=(
        FieldDefinition(
            "simplified",
            ValueType.FLAG,
            required=False,
            default=False,
            doc="Use the simplified SGCMQ formulation instead of the full GCMQ formulation",
        ),
        FieldDefinition(
            "int_scheme",
            ValueType.CHOICE,
            required=False,
            default="G",
            choices=_GCMQ_SCHEMES,
            doc="I for Irons, G for Gauss, L for Lobatto. Automatic uses G, or I if simplified.",
        ),
    ),
    selector_defaults={"int_scheme": {True: "I"}},
    command_variants=_GCMQ_VARIANTS,
    parameter_variants={"objective_length": _GCMQ_OBJECTIVE_LENGTH_VARIANTS},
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
