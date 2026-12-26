"""Unit tests for dimension-aware quantities and deterministic formatting."""

from __future__ import annotations

import math

import pytest
from suanpan_fem.framework.units import (
    DENSITY,
    FORCE,
    LENGTH,
    PRESSURE,
    Dimension,
    Quantity,
    Vector3,
    format_number,
    gram_per_cubic_centimetre,
    kilogram_per_cubic_metre,
    kilonewton,
    megapascal,
    metre,
    millimetre,
    newton,
    pascal,
)


def test_unit_conversion_round_trips() -> None:
    length = millimetre.quantity(1500.0)
    assert length.value == pytest.approx(1.5)
    assert length.dimension == LENGTH
    assert length.to(metre) == pytest.approx(1.5)
    assert length.to(millimetre) == pytest.approx(1500.0)


def test_stress_and_force_units() -> None:
    stress = megapascal.quantity(210.0)
    assert stress.to(pascal) == pytest.approx(210_000_000.0)
    assert stress.dimension == PRESSURE
    force = kilonewton.quantity(2.0)
    assert force.to(newton) == pytest.approx(2000.0)
    assert force.dimension == FORCE


def test_density_units() -> None:
    density = gram_per_cubic_centimetre.quantity(7.9)
    assert density.dimension == DENSITY
    assert density.to(kilogram_per_cubic_metre) == pytest.approx(7900.0)


def test_quantity_arithmetic_and_checks() -> None:
    a = Quantity(2.0, LENGTH)
    b = Quantity(3.0, LENGTH)
    assert (a + b).value == pytest.approx(5.0)
    assert (b - a).value == pytest.approx(1.0)
    with pytest.raises(ValueError, match="incompatible dimensions"):
        a + Quantity(1.0, FORCE)


def test_dimension_algebra() -> None:
    assert (LENGTH * LENGTH).length == 2
    assert (FORCE / LENGTH**2) == PRESSURE
    assert (DENSITY * Dimension(length=3)).mass == 1


def test_vector_operations() -> None:
    x = Vector3(1.0, 0.0, 0.0)
    y = Vector3(0.0, 1.0, 0.0)
    assert x.dot(y) == 0.0
    assert x.cross(y) == Vector3(0.0, 0.0, 1.0)
    assert (x * 2.0).components() == (2.0, 0.0, 0.0)
    assert (x + y).norm() == pytest.approx(math.sqrt(2.0))


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0.0, "0"),
        (-0.0, "0"),
        (1, "1"),
        (2.0, "2"),
        (1.5, "1.5"),
        (1.0e-3, "0.001"),
        (1.2345678901234567, "1.2345678901234567"),
    ],
)
def test_format_number_is_deterministic(value: float | int, expected: str) -> None:
    assert format_number(value) == expected


def test_format_number_is_round_trip_safe() -> None:
    for value in (0.1, 1.0 / 3.0, -2.5e-13, 1.0e20):
        assert float(format_number(value)) == pytest.approx(value)
