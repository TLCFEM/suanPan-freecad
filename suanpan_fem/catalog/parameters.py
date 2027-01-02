"""Shared lookup and validation for catalog parameter declarations."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

from ..framework.fields import REQUIRED, FieldDefinition

ParameterValidator = Callable[[Mapping[str, object]], Iterable[str]]


class ParameterizedDefinition:
    """Common behavior for declarations with ordered parameter fields."""

    __slots__ = ()
    key: str
    parameters: tuple[FieldDefinition, ...]
    validators: tuple[ParameterValidator, ...]

    @property
    def parameter_names(self) -> tuple[str, ...]:
        """Return the names of the declared parameters."""
        return tuple(item.key for item in self.parameters)

    def parameter(self, key: str) -> FieldDefinition:
        """Return the parameter declaration named *key*."""
        for declaration in self.parameters:
            if declaration.key == key:
                return declaration
        raise KeyError(f"{self.key!r} has no parameter {key!r}")

    def default_parameters(self) -> dict[str, object]:
        """Return the defaults of optional parameters."""
        return {
            item.key: item.default
            for item in self.parameters
            if not item.required and item.default is not REQUIRED
        }

    def validate_parameters(self, parameters: Mapping[str, object]) -> tuple[str, ...]:
        """Check names, field values and cross-parameter rules in declaration order."""
        fields = self.parameters
        known = {item.key for item in fields}
        problems = [f"unknown parameter {name!r}" for name in parameters if name not in known]
        for item in fields:
            problems.extend(item.validate(parameters.get(item.key, item.default)))
        for rule in self.validators:
            problems.extend(rule(parameters))
        return tuple(problems)
