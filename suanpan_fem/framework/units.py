"""Dimension-aware quantities and deterministic numeric formatting.

The framework uses one internal unit convention: SI base units. Lengths are metres, masses are
kilograms, times are seconds, forces are newtons, and stresses are pascals. Adapters convert at the
external-system boundary (for example, FreeCAD millimetres and megapascals).
"""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
from typing import Self

__all__ = [
    "AREA",
    "DENSITY",
    "DIMENSIONLESS",
    "FORCE",
    "LENGTH",
    "PRESSURE",
    "TIME",
    "Dimension",
    "Quantity",
    "Unit",
    "Vector3",
    "format_number",
    "gram_per_cubic_centimetre",
    "kilogram_per_cubic_metre",
    "kilonewton",
    "megapascal",
    "metre",
    "millimetre",
    "newton",
    "pascal",
    "square_metre",
    "square_millimetre",
]

# --------------------------------------------------------------------------------------------------
# dimensions


@dataclass(frozen=True, slots=True)
class Dimension:
    """Exponent vector over the SI base dimensions."""

    length: int = 0
    mass: int = 0
    time: int = 0
    temperature: int = 0
    amount: int = 0
    luminous_intensity: int = 0

    def __mul__(self, other: Dimension) -> Dimension:
        return Dimension(
            self.length + other.length,
            self.mass + other.mass,
            self.time + other.time,
            self.temperature + other.temperature,
            self.amount + other.amount,
            self.luminous_intensity + other.luminous_intensity,
        )

    def __truediv__(self, other: Dimension) -> Dimension:
        return Dimension(
            self.length - other.length,
            self.mass - other.mass,
            self.time - other.time,
            self.temperature - other.temperature,
            self.amount - other.amount,
            self.luminous_intensity - other.luminous_intensity,
        )

    def __pow__(self, exponent: int) -> Dimension:
        return Dimension(
            self.length * exponent,
            self.mass * exponent,
            self.time * exponent,
            self.temperature * exponent,
            self.amount * exponent,
            self.luminous_intensity * exponent,
        )

    def __str__(self) -> str:
        return (
            f"L^{self.length} M^{self.mass} T^{self.time} "
            f"Theta^{self.temperature} N^{self.amount} J^{self.luminous_intensity}"
        )


DIMENSIONLESS = Dimension()
LENGTH = Dimension(length=1)
AREA = Dimension(length=2)
MASS = Dimension(mass=1)
TIME = Dimension(time=1)
FORCE = Dimension(length=1, mass=1, time=-2)
PRESSURE = Dimension(length=-1, mass=1, time=-2)
DENSITY = Dimension(length=-3, mass=1)


# --------------------------------------------------------------------------------------------------
# units


@dataclass(frozen=True, slots=True)
class Unit:
    """A named scale for a physical dimension."""

    symbol: str
    factor: float
    dimension: Dimension

    def quantity(self, value: float) -> Quantity:
        """Create a quantity from a value expressed in this unit."""
        return Quantity(float(value) * self.factor, self.dimension)

    def value_of(self, quantity: Quantity) -> float:
        """Return *quantity* expressed in this unit."""
        if quantity.dimension != self.dimension:
            raise ValueError(
                f"unit {self.symbol!r} has dimension {self.dimension}, "
                f"quantity has dimension {quantity.dimension}"
            )
        return quantity.value / self.factor


metre = Unit("m", 1.0, LENGTH)
millimetre = Unit("mm", 1.0e-3, LENGTH)
square_metre = Unit("m^2", 1.0, AREA)
square_millimetre = Unit("mm^2", 1.0e-6, AREA)
newton = Unit("N", 1.0, FORCE)
kilonewton = Unit("kN", 1.0e3, FORCE)
pascal = Unit("Pa", 1.0, PRESSURE)
megapascal = Unit("MPa", 1.0e6, PRESSURE)
kilogram_per_cubic_metre = Unit("kg/m^3", 1.0, DENSITY)
gram_per_cubic_centimetre = Unit("g/cm^3", 1.0e3, DENSITY)


# --------------------------------------------------------------------------------------------------
# quantities


@dataclass(frozen=True, slots=True)
class Quantity:
    """A scalar value with a physical dimension, stored in SI base units."""

    value: float
    dimension: Dimension = DIMENSIONLESS

    def __add__(self, other: Quantity) -> Quantity:
        self._check(other)
        return Quantity(self.value + other.value, self.dimension)

    def __sub__(self, other: Quantity) -> Quantity:
        self._check(other)
        return Quantity(self.value - other.value, self.dimension)

    def __mul__(self, other: float | Quantity) -> Quantity:
        if isinstance(other, Quantity):
            return Quantity(self.value * other.value, self.dimension * other.dimension)
        return Quantity(self.value * float(other), self.dimension)

    def __rmul__(self, other: float) -> Quantity:
        return Quantity(float(other) * self.value, self.dimension)

    def __truediv__(self, other: float | Quantity) -> Quantity:
        if isinstance(other, Quantity):
            return Quantity(self.value / other.value, self.dimension / other.dimension)
        return Quantity(self.value / float(other), self.dimension)

    def __neg__(self) -> Quantity:
        return Quantity(-self.value, self.dimension)

    def __abs__(self) -> Quantity:
        return Quantity(abs(self.value), self.dimension)

    def to(self, unit: Unit) -> float:
        """Return the value expressed in *unit*."""
        return unit.value_of(self)

    def is_dimensionless(self) -> bool:
        """Return whether this quantity carries no physical dimension."""
        return self.dimension == DIMENSIONLESS

    def _check(self, other: Quantity) -> None:
        if self.dimension != other.dimension:
            raise ValueError(f"incompatible dimensions: {self.dimension} and {other.dimension}")

    def __str__(self) -> str:
        return f"{format_number(self.value)} [{self.dimension}]"


# --------------------------------------------------------------------------------------------------
# vectors


@dataclass(frozen=True, slots=True)
class Vector3:
    """An immutable three-component vector in SI units."""

    x: float = 0.0
    y: float = 0.0
    z: float = 0.0

    @classmethod
    def zero(cls) -> Self:
        """Return the zero vector."""
        return cls()

    @classmethod
    def from_components(cls, values: tuple[float, float, float]) -> Self:
        """Build a vector from a three-tuple."""
        return cls(*values)

    def __add__(self, other: Vector3) -> Vector3:
        return Vector3(self.x + other.x, self.y + other.y, self.z + other.z)

    def __sub__(self, other: Vector3) -> Vector3:
        return Vector3(self.x - other.x, self.y - other.y, self.z - other.z)

    def __mul__(self, scalar: float) -> Vector3:
        return Vector3(self.x * scalar, self.y * scalar, self.z * scalar)

    def __rmul__(self, scalar: float) -> Vector3:
        return self * scalar

    def __truediv__(self, scalar: float) -> Vector3:
        return Vector3(self.x / scalar, self.y / scalar, self.z / scalar)

    def dot(self, other: Vector3) -> float:
        """Return the Euclidean inner product."""
        return self.x * other.x + self.y * other.y + self.z * other.z

    def cross(self, other: Vector3) -> Vector3:
        """Return the cross product."""
        return Vector3(
            self.y * other.z - self.z * other.y,
            self.z * other.x - self.x * other.z,
            self.x * other.y - self.y * other.x,
        )

    def norm(self) -> float:
        """Return the Euclidean length."""
        return sqrt(self.dot(self))

    def components(self) -> tuple[float, float, float]:
        """Return the components as a tuple."""
        return (self.x, self.y, self.z)


# --------------------------------------------------------------------------------------------------
# formatting


def format_number(value: float | int) -> str:
    """Format a number deterministically and round-trip safely.

    Integral values are rendered without a trailing decimal point. Floating-point values use
    Python's shortest round-trip representation, and negative zero is normalized to zero.
    """
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, int):
        return str(value)
    number = float(value)
    if number == 0.0:
        return "0"
    if number.is_integer() and abs(number) < 1.0e16:
        return str(int(number))
    return repr(number)
