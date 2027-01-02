"""Scalar conversion shared by FreeCAD property maps and editors."""

from __future__ import annotations

import math

from ...framework.fields import FieldDefinition, ValueType
from ...framework.units import DIMENSIONLESS, Quantity


def parse_scalar(raw: object, declaration: FieldDefinition) -> object | None:
    """Parse a declared scalar, returning None for invalid or unsupported input."""
    kind = declaration.value_type
    text = str(raw).strip()
    if kind in (ValueType.TEXT, ValueType.KEYWORD, ValueType.CHOICE):
        return text
    if kind is ValueType.FLAG:
        if text.lower() in {"true", "1", "yes", "on"}:
            return True
        if text.lower() in {"false", "0", "no", "off"}:
            return False
        return None
    if isinstance(raw, bool):
        return None
    try:
        if kind is ValueType.INTEGER:
            return int(text)
        if kind in (ValueType.REAL, ValueType.QUANTITY):
            number = float(text)
            if not math.isfinite(number):
                return None
            if kind is ValueType.QUANTITY:
                return Quantity(number, declaration.dimension or DIMENSIONLESS)
            return number
    except ValueError:
        return None
    return None
