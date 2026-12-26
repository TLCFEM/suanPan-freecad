"""Derived stress-field tests."""

from __future__ import annotations

import math

import pytest
from suanpan_fem.framework.results.derive import (
    derive_principal,
    derive_von_mises,
    invariants,
    max_shear,
    principal_stresses,
    von_mises,
)


def test_uniaxial_von_mises() -> None:
    assert von_mises((100.0, 0.0, 0.0, 0.0, 0.0, 0.0)) == pytest.approx(100.0)


def test_pure_shear_von_mises() -> None:
    assert von_mises((0.0, 0.0, 0.0, 50.0, 0.0, 0.0)) == pytest.approx(50.0 * math.sqrt(3.0))


def test_hydrostatic_stress_has_zero_von_mises() -> None:
    assert von_mises((-10.0, -10.0, -10.0, 0.0, 0.0, 0.0)) == pytest.approx(0.0)


def test_principal_stresses_diagonal() -> None:
    values = principal_stresses((1.0, 2.0, 3.0, 0.0, 0.0, 0.0))
    assert values == pytest.approx((3.0, 2.0, 1.0))
    assert max_shear((1.0, 2.0, 3.0, 0.0, 0.0, 0.0)) == pytest.approx(1.0)


def test_principal_stresses_rotate_to_diagonal() -> None:
    # A 45-degree rotation makes the shear eigenvector the maximum principal direction.
    angle = math.pi / 4.0
    c = math.cos(angle)
    s = math.sin(angle)
    tensor = (c * c, s * s, 0.0, c * s, 0.0, 0.0)
    values = principal_stresses(tensor)
    assert values[0] == pytest.approx(1.0)
    assert values[1] == pytest.approx(0.0, abs=1e-12)
    assert values[2] == pytest.approx(0.0, abs=1e-12)


def test_invariants_of_diagonal() -> None:
    assert invariants((1.0, 2.0, 3.0, 0.0, 0.0, 0.0)) == pytest.approx((6.0, 11.0, 6.0))


def test_derived_maps() -> None:
    values = {"a": (100.0, 0.0, 0.0, 0.0, 0.0, 0.0)}
    assert derive_von_mises(values)["a"] == pytest.approx(100.0)
    maximum, _, minimum, shear = derive_principal(values)
    assert maximum["a"] == pytest.approx(100.0)
    assert minimum["a"] == pytest.approx(0.0, abs=1e-6)
    assert shear["a"] == pytest.approx(50.0)
