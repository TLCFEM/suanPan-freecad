"""Pure derived-field calculations for symmetric stress and strain tensors.

Component order follows the FreeCAD mechanical result convention
``[xx, yy, zz, xy, xz, yz]``. These functions are used for headless verification and as a fallback
when the host does not provide an equivalent utility.
"""

from __future__ import annotations

import math
from collections.abc import Mapping

__all__ = [
    "derive_principal",
    "derive_von_mises",
    "invariants",
    "max_shear",
    "principal_stresses",
    "von_mises",
]


def von_mises(tensor: tuple[float, ...]) -> float:
    """Return the von Mises equivalent value of a six-component tensor."""
    xx, yy, zz, xy, xz, yz = tensor[:6]
    return math.sqrt(
        0.5 * ((xx - yy) ** 2 + (yy - zz) ** 2 + (zz - xx) ** 2)
        + 3.0 * (xy * xy + xz * xz + yz * yz)
    )


def invariants(tensor: tuple[float, ...]) -> tuple[float, float, float]:
    """Return the three invariants of a six-component symmetric tensor."""
    xx, yy, zz, xy, xz, yz = tensor[:6]
    first = xx + yy + zz
    second = xx * yy + yy * zz + zz * xx - xy * xy - xz * xz - yz * yz
    third = xx * yy * zz + 2.0 * xy * xz * yz - xx * yz * yz - yy * xz * xz - zz * xy * xy
    return first, second, third


def principal_stresses(tensor: tuple[float, ...]) -> tuple[float, float, float]:
    """Return the principal values ordered from maximum to minimum.

    The calculation uses the closed-form trigonometric solution for a real symmetric 3x3
    matrix, so it does not require a numerical library.
    """
    first, second, third = invariants(tensor)
    shift = first / 3.0
    p = second - first * first / 3.0
    q = 2.0 * first**3 / 27.0 - first * second / 3.0 + third
    if p >= 0.0:
        return (shift, shift, shift)
    radius = math.sqrt(-p / 3.0)
    cosine = q / (2.0 * radius**3)
    cosine = max(-1.0, min(1.0, cosine))
    angle = math.acos(cosine) / 3.0
    values = (
        shift + 2.0 * radius * math.cos(angle),
        shift + 2.0 * radius * math.cos(angle - 2.0 * math.pi / 3.0),
        shift + 2.0 * radius * math.cos(angle + 2.0 * math.pi / 3.0),
    )
    ordered = tuple(sorted(values, reverse=True))
    return (ordered[0], ordered[1], ordered[2])


def max_shear(tensor: tuple[float, ...]) -> float:
    """Return the maximum shear value derived from the principal values."""
    first, _, third = principal_stresses(tensor)
    return 0.5 * (first - third)


def derive_von_mises(values: Mapping[str, tuple[float, ...]]) -> dict[str, float]:
    """Return a von Mises value for each tensor in *values*."""
    return {key: von_mises(tensor) for key, tensor in values.items()}


def derive_principal(
    values: Mapping[str, tuple[float, ...]],
) -> tuple[dict[str, float], dict[str, float], dict[str, float], dict[str, float]]:
    """Return principal maximum, medium, minimum, and maximum-shear maps."""
    maximum: dict[str, float] = {}
    medium: dict[str, float] = {}
    minimum: dict[str, float] = {}
    shear: dict[str, float] = {}
    for key, tensor in values.items():
        p1, p2, p3 = principal_stresses(tensor)
        maximum[key] = p1
        medium[key] = p2
        minimum[key] = p3
        shear[key] = 0.5 * (p1 - p3)
    return maximum, medium, minimum, shear
