"""Generic field, command, and value definitions used by the compiler and serializer."""

from __future__ import annotations

import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from .identity import OriginRef
from .units import Dimension, Quantity

__all__ = [
    "REQUIRED",
    "CommandDefinition",
    "CommandEntity",
    "FieldDefinition",
    "Required",
    "TagRef",
    "ValidationError",
    "Validator",
    "ValueType",
    "all_positive",
    "non_empty",
    "non_negative",
    "one_of",
    "positive",
    "range_validator",
]


class ValueType(StrEnum):
    """Supported generic command-value kinds."""

    INTEGER = "integer"
    REAL = "real"
    QUANTITY = "quantity"
    QUANTITY_LIST = "quantity_list"
    FLAG = "flag"
    KEYWORD = "keyword"
    CHOICE = "choice"
    ENTITY_REF = "entity_ref"
    NODE_SELECTION = "node_selection"
    CELL_SELECTION = "cell_selection"
    DOF_SELECTION = "dof_selection"
    VECTOR = "vector"
    MATRIX = "matrix"
    LIST = "list"
    TEXT = "text"


class Required:
    """Sentinel representing a required field without a supplied value."""

    __slots__ = ()

    def __repr__(self) -> str:
        return "REQUIRED"

    def __bool__(self) -> bool:
        return False


REQUIRED = Required()

Validator = Callable[[Any], str | None]


@dataclass(frozen=True, slots=True)
class TagRef:
    """A reference to a deterministic solver tag by namespace and stable key.

    Command entities store tag references rather than integers so allocation can happen after
    lowering and before rendering, and so diagnostics can name the source entity.
    """

    namespace: str
    key: str


class ValidationError(ValueError):
    """Raised when a field value violates its declaration."""


@dataclass(frozen=True, slots=True)
class FieldDefinition:
    """Declaration of one positional or keyword command field.

    ``prefix`` renders the field as a keyword pair (``prefix value``) except for
    :attr:`ValueType.KEYWORD`, where the prefix is not emitted and the value itself is the literal
    keyword.
    """

    key: str
    value_type: ValueType
    dimension: Dimension | None = None
    required: bool = True
    default: Any = REQUIRED
    choices: tuple[Any, ...] = ()
    validators: tuple[Validator, ...] = ()
    prefix: str | None = None
    doc: str = ""

    @property
    def is_keyword(self) -> bool:
        """Return whether this field uses keyword syntax."""
        return self.prefix is not None

    def validate(self, value: Any) -> tuple[str, ...]:
        """Validate *value* and return human-readable problems."""
        problems: list[str] = []
        if value is REQUIRED or value is None:
            if self.required:
                problems.append(f"field {self.key!r} is required")
            return tuple(problems)
        if self.value_type is ValueType.QUANTITY:
            if not isinstance(value, Quantity):
                problems.append(f"field {self.key!r} must be a Quantity")
            elif not math.isfinite(value.value):
                problems.append(f"field {self.key!r} must be a finite Quantity")
            elif self.dimension is not None and value.dimension != self.dimension:
                problems.append(
                    f"field {self.key!r} must have dimension {self.dimension}, "
                    f"got {value.dimension}"
                )
        if self.value_type is ValueType.QUANTITY_LIST:
            if not isinstance(value, tuple | list):
                problems.append(f"field {self.key!r} must be a sequence of quantities")
            else:
                for index, item in enumerate(value):
                    if not isinstance(item, Quantity):
                        problems.append(f"field {self.key!r} item {index} must be a Quantity")
                    elif not math.isfinite(item.value):
                        problems.append(
                            f"field {self.key!r} item {index} must be a finite Quantity"
                        )
                    elif self.dimension is not None and item.dimension != self.dimension:
                        problems.append(
                            f"field {self.key!r} item {index} must have dimension "
                            f"{self.dimension}, got {item.dimension}"
                        )
        if self.value_type is ValueType.INTEGER and not isinstance(value, int):
            problems.append(f"field {self.key!r} must be an integer")
        if self.value_type is ValueType.REAL and (
            not isinstance(value, int | float) or not math.isfinite(value)
        ):
            problems.append(f"field {self.key!r} must be a finite real number")
        if self.value_type is ValueType.FLAG and not isinstance(value, bool):
            problems.append(f"field {self.key!r} must be a boolean flag")
        if self.value_type is ValueType.TEXT and not isinstance(value, str):
            problems.append(f"field {self.key!r} must be text")
        if self.value_type is ValueType.NODE_SELECTION and not isinstance(value, tuple):
            problems.append(f"field {self.key!r} must be a tuple of node tags")
        if self.value_type is ValueType.MATRIX:
            if not isinstance(value, tuple | list):
                problems.append(f"field {self.key!r} must be a matrix of rows")
            elif any(
                not isinstance(row, tuple | list) and not hasattr(row, "node_id") for row in value
            ):
                problems.append(f"field {self.key!r} matrix rows must be sequences")
        if self.choices and value not in self.choices:
            problems.append(f"field {self.key!r} must be one of {self.choices!r}")
        for validator in self.validators:
            problem = validator(value)
            if problem is not None:
                problems.append(f"field {self.key!r}: {problem}")
        return tuple(problems)


@dataclass(frozen=True, slots=True)
class CommandDefinition:
    """A solver command shape: leading tokens plus ordered positional fields."""

    key: str
    tokens: tuple[str, ...]
    tag_namespace: str | None
    fields: tuple[FieldDefinition, ...] = ()
    ordering_group: str | None = None
    line_comment: str | None = None

    def field(self, key: str) -> FieldDefinition:
        """Return the field declaration named *key*."""
        for declaration in self.fields:
            if declaration.key == key:
                return declaration
        raise KeyError(f"command {self.key!r} has no field {key!r}")

    @property
    def field_names(self) -> tuple[str, ...]:
        """Return the declared field keys in input order."""
        return tuple(declaration.key for declaration in self.fields)


@dataclass(frozen=True, slots=True)
class CommandEntity:
    """A concrete command instance emitted by the compiler."""

    definition_key: str
    values: tuple[tuple[str, Any], ...] = field(default_factory=tuple)
    origin: OriginRef | None = None

    def value(self, key: str) -> Any:
        """Return the value of field *key* (``REQUIRED`` when absent)."""
        for name, value in self.values:
            if name == key:
                return value
        return REQUIRED

    def as_mapping(self) -> dict[str, Any]:
        """Return the values as a plain mapping."""
        return dict(self.values)


def positive(value: Any) -> str | None:
    """Validate that a numeric or quantity value is strictly positive."""
    number = value.value if isinstance(value, Quantity) else value
    if isinstance(number, int | float) and number <= 0:
        return "must be positive"
    return None


def non_negative(value: Any) -> str | None:
    """Validate that a numeric or quantity value is non-negative."""
    number = value.value if isinstance(value, Quantity) else value
    if isinstance(number, int | float) and number < 0:
        return "must be non-negative"
    return None


def non_empty(value: Any) -> str | None:
    """Validate that a sequence value contains at least one item."""
    if isinstance(value, tuple | list) and not value:
        return "must not be empty"
    return None


def all_positive(value: Any) -> str | None:
    """Validate that every item in a numeric or quantity sequence is positive."""
    if not isinstance(value, tuple | list):
        return None
    for item in value:
        if positive(item) is not None:
            return "must contain only positive values"
    return None


def range_validator(
    low: float,
    high: float,
    *,
    low_inclusive: bool = True,
    high_inclusive: bool = True,
) -> Validator:
    """Return a validator enforcing a numeric interval."""

    def check(value: Any) -> str | None:
        number = value.value if isinstance(value, Quantity) else value
        if not isinstance(number, int | float):
            return "must be numeric"
        above = number >= low if low_inclusive else number > low
        below = number <= high if high_inclusive else number < high
        if not above or not below:
            left = "[" if low_inclusive else "("
            right = "]" if high_inclusive else ")"
            return f"must lie in {left}{low}, {high}{right}"
        return None

    return check


def one_of(values: Iterable[Any]) -> Validator:
    """Return a validator enforcing membership in *values*."""
    allowed = tuple(values)

    def check(value: Any) -> str | None:
        if value not in allowed:
            return f"must be one of {allowed!r}"
        return None

    return check
