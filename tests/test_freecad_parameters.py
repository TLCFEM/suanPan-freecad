"""Property-map conversion is testable without loading FreeCAD or Qt."""

import pytest
from suanpan_fem.adapters.freecad.parameters import parse_scalar
from suanpan_fem.framework.fields import FieldDefinition, ValueType
from suanpan_fem.framework.units import PRESSURE, Quantity


@pytest.mark.parametrize(
    ("kind", "raw", "expected"),
    [
        (ValueType.INTEGER, " 3 ", 3),
        (ValueType.INTEGER, "3.5", None),
        (ValueType.INTEGER, True, None),
        (ValueType.REAL, "2e-3", 0.002),
        (ValueType.REAL, False, None),
        (ValueType.REAL, "NaN", None),
        (ValueType.REAL, "1e999", None),
        (ValueType.FLAG, " Yes ", True),
        (ValueType.FLAG, "OFF", False),
        (ValueType.FLAG, "invalid", None),
        (ValueType.CHOICE, " I ", "I"),
        (ValueType.MATRIX, "1", None),
    ],
)
def test_scalar_property_conversion(kind, raw, expected):
    value = parse_scalar(raw, FieldDefinition("option", kind))
    assert type(value) is type(expected)
    assert value == expected


def test_quantity_property_preserves_declared_dimension():
    field = FieldDefinition("stress", ValueType.QUANTITY, dimension=PRESSURE)
    assert parse_scalar("2.1e11", field) == Quantity(2.1e11, PRESSURE)
    assert parse_scalar("inf", field) is None
