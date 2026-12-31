"""Render compiled command entities into a canonical solver deck."""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping

from ..diagnostics import Diagnostic, DiagnosticBag
from ..fields import (
    REQUIRED,
    CommandDefinition,
    CommandEntity,
    FieldDefinition,
    TagRef,
    ValueType,
)
from ..units import Quantity, format_number

__all__ = ["render_deck"]

TagLookup = Callable[[str, str], int]


def _solver_number(value: float | int) -> str:
    if isinstance(value, bool):
        raise ValueError("expected a number, got a boolean")
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"non-finite number {value!r}")
    return format_number(value)


def render_deck(
    commands: tuple[CommandEntity, ...],
    definitions: Mapping[str, CommandDefinition],
    tag_lookup: TagLookup,
) -> tuple[str, tuple[Diagnostic, ...]]:
    """Serialize *commands* to canonical, deterministic text."""
    bag = DiagnosticBag()
    lines: list[str] = []
    for entity in commands:
        definition = definitions.get(entity.definition_key)
        if definition is None:
            bag.error(
                "render.command.unknown",
                f"command {entity.definition_key!r} has no definition",
                entity.origin,
            )
            continue
        values = entity.as_mapping()
        parts: list[str] = list(definition.tokens)
        present_after = False
        for declaration in reversed(definition.fields):
            value = values.get(declaration.key, REQUIRED)
            if _is_present(value):
                present_after = True
                continue
            if declaration.required or not present_after:
                continue
            # An optional positional gap must be filled so later values keep their slots.
            values[declaration.key] = _placeholder(declaration)

        for declaration in definition.fields:
            value = values.get(declaration.key, REQUIRED)
            if not _is_present(value):
                if declaration.required:
                    bag.error(
                        "render.field.required",
                        f"command {definition.key!r} is missing field {declaration.key!r}",
                        entity.origin,
                    )
                continue
            try:
                rendered = _render_value(declaration, value, tag_lookup, bag, entity)
                if rendered is not None and any(char in rendered for char in "\r\n\0"):
                    raise ValueError("line break or null character")
            except ValueError as error:
                bag.error(
                    "render.field.invalid",
                    f"invalid value for {definition.key}.{declaration.key}: {error}",
                    entity.origin,
                )
                continue
            if rendered is None:
                continue
            if declaration.prefix and declaration.value_type is not ValueType.KEYWORD:
                parts.append(declaration.prefix)
            parts.append(rendered)
        lines.append(" ".join(parts))

    return "\n".join(lines) + ("\n" if lines else ""), bag.items


def _is_present(value: object) -> bool:
    return value is not REQUIRED and value is not None


def _placeholder(declaration: FieldDefinition) -> object:
    if declaration.default is not REQUIRED and declaration.default is not None:
        return declaration.default
    if declaration.value_type is ValueType.QUANTITY:
        from ..units import DIMENSIONLESS

        return Quantity(0.0, declaration.dimension or DIMENSIONLESS)
    if declaration.value_type is ValueType.QUANTITY_LIST:
        return ()
    if declaration.value_type is ValueType.INTEGER:
        return 0
    if declaration.value_type is ValueType.REAL:
        return 0.0
    if declaration.value_type is ValueType.FLAG:
        return False
    if declaration.value_type in (ValueType.KEYWORD, ValueType.CHOICE, ValueType.TEXT):
        return ""
    if declaration.value_type in (
        ValueType.NODE_SELECTION,
        ValueType.CELL_SELECTION,
        ValueType.LIST,
    ):
        return ()
    return ""


def _render_value(
    declaration: FieldDefinition,
    value: object,
    tag_lookup: TagLookup,
    bag: DiagnosticBag,
    entity: CommandEntity,
) -> str | None:
    kind = declaration.value_type
    if kind is ValueType.QUANTITY:
        if isinstance(value, Quantity):
            return _solver_number(value.value)
        if isinstance(value, int | float):
            return _solver_number(value)
        bag.error(
            "render.value.quantity",
            f"field {declaration.key!r} is not a quantity",
            entity.origin,
        )
        return None
    if kind is ValueType.INTEGER:
        if isinstance(value, TagRef):
            return str(tag_lookup(value.namespace, value.key))
        if isinstance(value, bool):
            raise ValueError("expected an integer, got a boolean")
        if isinstance(value, int):
            return str(value)
        bag.error(
            "render.value.integer",
            f"field {declaration.key!r} is not an integer",
            entity.origin,
        )
        return None
    if kind is ValueType.REAL:
        if isinstance(value, Quantity):
            return _solver_number(value.value)
        if isinstance(value, int | float):
            return _solver_number(value)
        bag.error(
            "render.value.real",
            f"field {declaration.key!r} is not a real number",
            entity.origin,
        )
        return None
    if kind is ValueType.FLAG:
        if not isinstance(value, bool):
            raise ValueError("expected a boolean flag")
        return "true" if value else "false"
    if kind in (ValueType.KEYWORD, ValueType.CHOICE, ValueType.TEXT):
        return str(value)
    if kind is ValueType.ENTITY_REF:
        if isinstance(value, TagRef):
            return str(tag_lookup(value.namespace, value.key))
        return str(value)
    if kind is ValueType.QUANTITY_LIST:
        if not isinstance(value, tuple | list):
            bag.error(
                "render.value.quantity_list",
                f"field {declaration.key!r} is not a sequence of quantities",
                entity.origin,
            )
            return None
        rendered = []
        for item in value:
            if isinstance(item, Quantity):
                rendered.append(_solver_number(item.value))
            elif isinstance(item, int | float):
                rendered.append(_solver_number(item))
            else:
                bag.error(
                    "render.value.quantity_list",
                    f"field {declaration.key!r} contains a non-numeric item",
                    entity.origin,
                )
                return None
        return " ".join(rendered)
    if kind in (
        ValueType.NODE_SELECTION,
        ValueType.CELL_SELECTION,
        ValueType.LIST,
    ):
        if not isinstance(value, tuple | list):
            bag.error(
                "render.value.selection",
                f"field {declaration.key!r} is not an ordered selection",
                entity.origin,
            )
            return None
        rendered = [
            str(tag_lookup(item.namespace, item.key)) if isinstance(item, TagRef) else str(item)
            for item in value
        ]
        return " ".join(rendered)
    if kind is ValueType.VECTOR:
        components = value.components() if hasattr(value, "components") else value
        return " ".join(_solver_number(item) for item in components)
    if kind is ValueType.DOF_SELECTION:
        return " ".join(str(item) for item in value)
    if kind is ValueType.MATRIX:
        if not isinstance(value, tuple | list):
            bag.error(
                "render.value.matrix",
                f"field {declaration.key!r} is not a matrix of rows",
                entity.origin,
            )
            return None
        rendered: list[str] = []
        for row in value:
            if not isinstance(row, tuple | list):
                bag.error(
                    "render.value.matrix",
                    f"field {declaration.key!r} matrix rows must be sequences",
                    entity.origin,
                )
                return None
            for item in row:
                text = _render_matrix_item(item, declaration, tag_lookup, bag, entity)
                if text is None:
                    return None
                rendered.append(text)
        return " ".join(rendered)
    bag.error(
        "render.value.unsupported",
        f"field {declaration.key!r} uses unsupported value type {kind.value!r}",
        entity.origin,
    )
    return None


def _render_matrix_item(
    item: object,
    declaration: FieldDefinition,
    tag_lookup: TagLookup,
    bag: DiagnosticBag,
    entity: CommandEntity,
) -> str | None:
    if isinstance(item, TagRef):
        return str(tag_lookup(item.namespace, item.key))
    if isinstance(item, Quantity):
        return _solver_number(item.value)
    if isinstance(item, bool):
        return "1" if item else "0"
    if isinstance(item, int | float):
        return _solver_number(item)
    if isinstance(item, str):
        return item
    bag.error(
        "render.value.matrix",
        f"field {declaration.key!r} contains an unsupported matrix item",
        entity.origin,
    )
    return None
