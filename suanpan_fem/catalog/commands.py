"""Shared command declarations used by catalog entries."""

from __future__ import annotations

from ..framework.fields import (
    CommandDefinition,
    FieldDefinition,
    ValueType,
    range_validator,
)
from ..framework.units import DENSITY, FORCE, LENGTH, PRESSURE

__all__ = [
    "AMPLITUDE_ZERO",
    "CLOAD_COMMAND",
    "DISPLACEMENT_COMMAND",
    "FIX_COMMAND",
    "MATERIAL_ELASTIC2D",
    "MATERIAL_ELASTIC3D",
    "NODE_COMMAND",
    "PLOT_SAVE_COMMAND",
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

MATERIAL_ELASTIC2D = CommandDefinition(
    key="material.elastic2d",
    tokens=("material", "Elastic2D"),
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
        FieldDefinition(
            "plane_type",
            ValueType.INTEGER,
            required=False,
            default=None,
            choices=(0, 1),
        ),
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

FIX_COMMAND = CommandDefinition(
    key="constraint.fix",
    tokens=("fix",),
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

STEP_STATIC_COMMAND = CommandDefinition(
    key="analysis.step.static",
    tokens=("step", "static"),
    tag_namespace="analysis",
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

AMPLITUDE_ZERO = 0
