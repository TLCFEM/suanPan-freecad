"""Shared command declarations used by catalog entries."""

from __future__ import annotations

from ..framework.fields import (
    CommandDefinition,
    FieldDefinition,
    ValueType,
    all_positive,
    non_empty,
    non_negative,
    positive,
    range_validator,
)
from ..framework.units import DENSITY, FORCE, LENGTH, PRESSURE, TIME, Quantity

__all__ = [
    "AMPLITUDE_TABULAR",
    "AMPLITUDE_ZERO",
    "CLOAD_COMMAND",
    "DISPLACEMENT_COMMAND",
    "MATERIAL_BILINEAR_J2",
    "MATERIAL_BLATZKO",
    "MATERIAL_CDP",
    "MATERIAL_ELASTIC1D",
    "MATERIAL_ELASTIC3D",
    "MATERIAL_MOONEY_RIVLIN",
    "MATERIAL_PLANE_STRAIN",
    "MATERIAL_PLANE_STRESS",
    "MATERIAL_YEOH",
    "MPC_COMMAND",
    "NODE_COMMAND",
    "ORIENTATION_B3DC",
    "ORIENTATION_B3DL",
    "PENALTY_BC_COMMAND",
    "PLOT_SAVE_COMMAND",
    "RECORDER_MODAL_COMMAND",
    "SAVE_RECORDER_COMMAND",
    "SECTION_CIRCLE2D",
    "SECTION_CIRCLE3D",
    "SECTION_RECTANGLE2D",
    "SECTION_RECTANGLE3D",
    "STEP_DYNAMIC_COMMAND",
    "STEP_FREQUENCY_COMMAND",
    "STEP_STATIC_COMMAND",
]

NODE_COMMAND = CommandDefinition(
    key="node",
    tokens=("node",),
    tag_namespace="node",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("x", ValueType.QUANTITY, LENGTH),
        FieldDefinition("y", ValueType.QUANTITY, LENGTH),
        FieldDefinition("z", ValueType.QUANTITY, LENGTH),
    ),
)

MATERIAL_ELASTIC3D = CommandDefinition(
    key="material.elastic3d",
    tokens=("material", "Elastic3D"),
    tag_namespace="material",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("young_modulus", ValueType.QUANTITY, PRESSURE),
        FieldDefinition(
            "poissons_ratio",
            ValueType.REAL,
            validators=(range_validator(-1.0, 0.5),),
        ),
        FieldDefinition("density", ValueType.QUANTITY, DENSITY, required=False, default=None),
    ),
)

MATERIAL_ELASTIC1D = CommandDefinition(
    key="material.elastic1d",
    tokens=("material", "Elastic1D"),
    tag_namespace="material",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("young_modulus", ValueType.QUANTITY, PRESSURE),
        FieldDefinition("density", ValueType.QUANTITY, DENSITY, required=False, default=None),
    ),
)


MATERIAL_BILINEAR_J2 = CommandDefinition(
    key="material.bilinear_j2",
    tokens=("material", "BilinearJ2"),
    tag_namespace="material",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("young_modulus", ValueType.QUANTITY, PRESSURE, validators=(positive,)),
        FieldDefinition(
            "poissons_ratio",
            ValueType.REAL,
            validators=(range_validator(-1.0, 0.5, high_inclusive=False),),
        ),
        FieldDefinition("yield_stress", ValueType.QUANTITY, PRESSURE, validators=(positive,)),
        FieldDefinition(
            "hardening_ratio",
            ValueType.REAL,
            required=False,
            default=0.0,
            validators=(range_validator(0.0, 1.0, high_inclusive=False),),
        ),
        FieldDefinition(
            "beta",
            ValueType.REAL,
            required=False,
            default=1.0,
            validators=(range_validator(0.0, 1.0),),
        ),
        FieldDefinition("density", ValueType.QUANTITY, DENSITY, required=False, default=None),
    ),
)

MATERIAL_BLATZKO = CommandDefinition(
    key="material.blatz_ko",
    tokens=("material", "BlatzKo"),
    tag_namespace="material",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("young_modulus", ValueType.QUANTITY, PRESSURE, validators=(positive,)),
        FieldDefinition(
            "poissons_ratio",
            ValueType.REAL,
            validators=(range_validator(-0.5, 0.5, low_inclusive=False, high_inclusive=False),),
        ),
        FieldDefinition("density", ValueType.QUANTITY, DENSITY, required=False, default=None),
    ),
)

MATERIAL_MOONEY_RIVLIN = CommandDefinition(
    key="material.mooney_rivlin",
    tokens=("material", "MooneyRivlin"),
    tag_namespace="material",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition(
            "bulk_modulus",
            ValueType.QUANTITY,
            PRESSURE,
            validators=(positive,),
        ),
        FieldDefinition("a10", ValueType.QUANTITY, PRESSURE, validators=(positive,)),
        FieldDefinition("a01", ValueType.QUANTITY, PRESSURE, validators=(positive,)),
        FieldDefinition("density", ValueType.QUANTITY, DENSITY, required=False, default=None),
    ),
)

MATERIAL_CDP = CommandDefinition(
    key="material.cdp",
    tokens=("material", "CDP"),
    tag_namespace="material",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("young_modulus", ValueType.QUANTITY, PRESSURE, validators=(positive,)),
        FieldDefinition(
            "poissons_ratio",
            ValueType.REAL,
            validators=(range_validator(-1.0, 0.5, high_inclusive=False),),
        ),
        FieldDefinition("crack_stress", ValueType.QUANTITY, PRESSURE, validators=(positive,)),
        FieldDefinition("crush_stress", ValueType.QUANTITY, PRESSURE, validators=(positive,)),
        FieldDefinition("crack_energy", ValueType.QUANTITY, PRESSURE, validators=(positive,)),
        FieldDefinition("crush_energy", ValueType.QUANTITY, PRESSURE, validators=(positive,)),
        FieldDefinition(
            "tension_hardening",
            ValueType.REAL,
            validators=(range_validator(0.0, 1.0, low_inclusive=False, high_inclusive=False),),
        ),
        FieldDefinition(
            "compression_hardening",
            ValueType.REAL,
            validators=(
                range_validator(1.0, float("inf"), low_inclusive=False, high_inclusive=False),
            ),
        ),
        FieldDefinition(
            "tension_stiffness_ratio",
            ValueType.REAL,
            validators=(range_validator(0.0, 1.0, low_inclusive=False, high_inclusive=False),),
        ),
        FieldDefinition(
            "compression_stiffness_ratio",
            ValueType.REAL,
            validators=(range_validator(0.0, 1.0, low_inclusive=False, high_inclusive=False),),
        ),
        FieldDefinition("dilatancy", ValueType.REAL, validators=(non_negative,)),
        FieldDefinition(
            "biaxial_ratio",
            ValueType.REAL,
            validators=(
                range_validator(1.0, float("inf"), low_inclusive=False, high_inclusive=False),
            ),
        ),
        FieldDefinition(
            "stiffness_recovery",
            ValueType.REAL,
            validators=(range_validator(0.0, 1.0),),
        ),
        FieldDefinition("density", ValueType.QUANTITY, DENSITY, required=False, default=None),
    ),
)

MATERIAL_YEOH = CommandDefinition(
    key="material.yeoh",
    tokens=("material", "Yeoh"),
    tag_namespace="material",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition(
            "a0",
            ValueType.QUANTITY_LIST,
            PRESSURE,
            validators=(non_empty,),
        ),
        FieldDefinition(
            "a1",
            ValueType.QUANTITY_LIST,
            PRESSURE,
            validators=(non_empty, all_positive),
        ),
        FieldDefinition("density", ValueType.QUANTITY, DENSITY, required=False, default=None),
    ),
)

_SECTION_TAG = FieldDefinition("tag", ValueType.INTEGER)
_SECTION_MATERIAL = FieldDefinition("material", ValueType.INTEGER)


def integration_points(key: str, default: int, minimum: int) -> FieldDefinition:
    """Reject orders that suanPan would silently clamp before constructing the rule."""
    return FieldDefinition(
        key,
        ValueType.INTEGER,
        required=False,
        default=default,
        validators=(range_validator(minimum, 20),),
        doc=f"Integration point count ({minimum} to 20)",
    )


SECTION_RECTANGLE2D = CommandDefinition(
    key="section.rectangle2d",
    tokens=("section", "Rectangle2D"),
    tag_namespace="section",
    fields=(
        _SECTION_TAG,
        FieldDefinition("width", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        FieldDefinition("height", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        _SECTION_MATERIAL,
        integration_points("int_pt", 6, 1),
        FieldDefinition("eccentricity", ValueType.REAL, required=False, default=0.0),
    ),
)

SECTION_CIRCLE2D = CommandDefinition(
    key="section.circle2d",
    tokens=("section", "Circle2D"),
    tag_namespace="section",
    fields=(
        _SECTION_TAG,
        FieldDefinition("radius", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        _SECTION_MATERIAL,
        integration_points("int_pt", 6, 2),
        FieldDefinition("eccentricity", ValueType.REAL, required=False, default=0.0),
    ),
)

SECTION_RECTANGLE3D = CommandDefinition(
    key="section.rectangle3d",
    tokens=("section", "Rectangle3D"),
    tag_namespace="section",
    fields=(
        _SECTION_TAG,
        FieldDefinition("width", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        FieldDefinition("height", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        _SECTION_MATERIAL,
        integration_points("int_pt", 6, 3),
        FieldDefinition("eccentricity_a", ValueType.REAL, required=False, default=0.0),
        FieldDefinition("eccentricity_b", ValueType.REAL, required=False, default=0.0),
    ),
)

SECTION_CIRCLE3D = CommandDefinition(
    key="section.circle3d",
    tokens=("section", "Circle3D"),
    tag_namespace="section",
    fields=(
        _SECTION_TAG,
        FieldDefinition("radius", ValueType.QUANTITY, LENGTH, validators=(positive,)),
        _SECTION_MATERIAL,
        integration_points("int_pt", 6, 2),
        FieldDefinition("eccentricity_y", ValueType.REAL, required=False, default=0.0),
        FieldDefinition("eccentricity_z", ValueType.REAL, required=False, default=0.0),
    ),
)

ORIENTATION_B3DL = CommandDefinition(
    key="orientation.b3dl",
    tokens=("orientation", "B3DL"),
    tag_namespace="orientation",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("xyz", ValueType.VECTOR),
    ),
)

ORIENTATION_B3DC = CommandDefinition(
    key="orientation.b3dc",
    tokens=("orientation", "B3DC"),
    tag_namespace="orientation",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("xyz", ValueType.VECTOR),
    ),
)

MATERIAL_PLANE_STRESS = CommandDefinition(
    key="material.plane_stress",
    tokens=("material", "PlaneStress"),
    tag_namespace="material",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("material", ValueType.INTEGER),
    ),
)

MATERIAL_PLANE_STRAIN = CommandDefinition(
    key="material.plane_strain",
    tokens=("material", "PlaneStrain"),
    tag_namespace="material",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("material", ValueType.INTEGER),
    ),
)

PENALTY_BC_COMMAND = CommandDefinition(
    key="constraint.penaltybc",
    tokens=("penaltybc",),
    tag_namespace="constraint",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition(
            "dof",
            ValueType.CHOICE,
            choices=("E", "P", "1", "2", "3", "4", "5", "6"),
        ),
        FieldDefinition("nodes", ValueType.NODE_SELECTION),
    ),
)

DISPLACEMENT_COMMAND = CommandDefinition(
    key="load.displacement",
    tokens=("displacement",),
    tag_namespace="load",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("amplitude", ValueType.INTEGER),
        FieldDefinition("magnitude", ValueType.QUANTITY),
        FieldDefinition(
            "dof",
            ValueType.CHOICE,
            choices=("1", "2", "3", "4", "5", "6"),
        ),
        FieldDefinition("nodes", ValueType.NODE_SELECTION),
    ),
)

CLOAD_COMMAND = CommandDefinition(
    key="load.cload",
    tokens=("cload",),
    tag_namespace="load",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("amplitude", ValueType.INTEGER),
        FieldDefinition("magnitude", ValueType.QUANTITY, FORCE),
        FieldDefinition(
            "dof",
            ValueType.CHOICE,
            choices=("1", "2", "3", "4", "5", "6"),
        ),
        FieldDefinition("nodes", ValueType.NODE_SELECTION),
    ),
)

MPC_COMMAND = CommandDefinition(
    key="constraint.mpc",
    tokens=("mpc",),
    tag_namespace="constraint",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("amplitude", ValueType.INTEGER),
        FieldDefinition(
            "magnitude",
            ValueType.REAL,
            required=False,
            default=0.0,
            doc="Right-hand-side magnitude of the multipoint constraint",
        ),
        FieldDefinition(
            "terms",
            ValueType.MATRIX,
            validators=(non_empty,),
            doc="Node, degree-of-freedom, and weight triples",
        ),
    ),
)

STEP_STATIC_COMMAND = CommandDefinition(
    key="analysis.step.static",
    tokens=("step", "static"),
    tag_namespace="analysis",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition(
            "time",
            ValueType.QUANTITY,
            TIME,
            required=False,
            default=Quantity(1.0, TIME),
            doc="Pseudo-time period of the static step",
        ),
    ),
)

STEP_FREQUENCY_COMMAND = CommandDefinition(
    key="analysis.step.frequency",
    tokens=("step", "frequency"),
    tag_namespace="analysis",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition(
            "num_mode",
            ValueType.INTEGER,
            validators=(positive,),
            doc="Number of eigenpairs requested by the frequency step",
        ),
        FieldDefinition(
            "type",
            ValueType.CHOICE,
            choices=("S", "L"),
            required=False,
            default="S",
            doc="Eigenvalue target: S for smallest magnitude, L for largest magnitude",
        ),
    ),
)

STEP_DYNAMIC_COMMAND = CommandDefinition(
    key="analysis.step.dynamic",
    tokens=("step", "dynamic"),
    tag_namespace="analysis",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition(
            "time",
            ValueType.QUANTITY,
            TIME,
            required=False,
            default=Quantity(1.0, TIME),
            doc="Time period of the dynamic step",
        ),
    ),
)

RECORDER_MODAL_COMMAND = CommandDefinition(
    key="analysis.recorder_modal",
    tokens=("recorder",),
    tag_namespace=None,
    ordering_group="analysis",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("file_type", ValueType.CHOICE, choices=("hdf5", "plain")),
        FieldDefinition("object_type", ValueType.CHOICE, choices=("Modal",)),
        FieldDefinition("dofs", ValueType.DOF_SELECTION),
    ),
)

SAVE_RECORDER_COMMAND = CommandDefinition(
    key="analysis.save_recorder",
    tokens=("save", "recorder"),
    tag_namespace=None,
    ordering_group="analysis",
    fields=(FieldDefinition("tag", ValueType.INTEGER),),
)

PLOT_SAVE_COMMAND = CommandDefinition(
    key="output.plot_save",
    tokens=("plot", "save"),
    tag_namespace=None,
    ordering_group="output",
    fields=(
        FieldDefinition("path", ValueType.TEXT),
        FieldDefinition("type", ValueType.CHOICE, prefix="type"),
        FieldDefinition("scale", ValueType.REAL, prefix="scale", required=False, default=0.0),
        FieldDefinition(
            "grouping",
            ValueType.KEYWORD,
            required=False,
            default=None,
            choices=("element", "material", "section"),
        ),
    ),
)

AMPLITUDE_TABULAR = CommandDefinition(
    key="amplitude.tabular",
    tokens=("amplitude", "Tabular"),
    tag_namespace="amplitude",
    fields=(
        FieldDefinition("tag", ValueType.INTEGER),
        FieldDefinition("file", ValueType.TEXT),
    ),
)

AMPLITUDE_ZERO = 0
